"""Monte Carlo gameweek simulator for Manager of the Week.

Each simulated week:
1. every player's minutes band is drawn from the minutes model (didn't play / 1-59 / 60+);
2. points = expected points for that band + a residual drawn from real past errors;
3. teammates share a "team had a good/bad day" factor (Gaussian copula), so clean sheets and
   goals move together like they do in real matches;
4. auto-subs and vice-captain cover are applied, then each manager's score is totalled.

The same draws score you and every rival, so the comparison is like-for-like.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from scipy.special import ndtr

from predictor import config

POS_IDX = {p: i for i, p in enumerate(config.POSITIONS)}
MIN_COUNT = np.array([config.XI_MIN[p] for p in config.POSITIONS])
MAX_COUNT = np.array([config.XI_MAX[p] for p in config.POSITIONS])


@dataclass
class Lineup:
    name: str
    xi: list[int]
    bench: list[int]  # GK first, then outfield in sub order
    captain: int
    vice: int
    cap_mult: int = 2
    bench_boost: bool = False
    hits: int = 0
    meta: dict = field(default_factory=dict)


def simulate_points(dist: pd.DataFrame, residuals: dict[str, np.ndarray], elements: list[int],
                    n_sims: int = config.N_SIMS, rho: float = config.TEAM_CORRELATION,
                    seed: int = config.SEED) -> tuple[np.ndarray, np.ndarray]:
    """Simulated points and 'played' flags, shape (n_sims, len(elements)).

    ``dist``: one row per (element, fixture) for the GW with p0, p1, p2, e1, e2, position,
    team_id, fixture. Players with no row (blank GW / unknown) score 0 and don't play.
    """
    rng = np.random.default_rng(seed)
    col = {e: j for j, e in enumerate(elements)}
    rows = dist[dist["element"].isin(col)].reset_index(drop=True)
    pts = np.zeros((n_sims, len(elements)))
    played = np.zeros((n_sims, len(elements)), dtype=bool)
    if rows.empty:
        return pts, played

    R = len(rows)
    probs = rows[["p0", "p1", "p2"]].to_numpy(float)
    probs = probs / probs.sum(axis=1, keepdims=True)
    u = rng.random((n_sims, R))
    band = (u > probs[:, 0]).astype(int) + (u > probs[:, 0] + probs[:, 1]).astype(int)

    groups, g_idx = np.unique(rows[["fixture", "team_id"]].astype(str).agg("|".join, axis=1),
                              return_inverse=True)
    z = rho * rng.standard_normal((n_sims, len(groups)))[:, g_idx] + np.sqrt(1 - rho**2) * rng.standard_normal((n_sims, R))
    q = ndtr(z)

    mean = np.where(band == 2, rows["e2"].to_numpy(), rows["e1"].to_numpy())
    resid = np.zeros((n_sims, R))
    for r in range(R):
        pos = rows.at[r, "position"]
        for b in (1, 2):
            pool = residuals.get(f"{pos}|{b}")
            mask = band[:, r] == b
            if pool is None or len(pool) == 0 or not mask.any():
                continue
            idx = np.minimum((q[mask, r] * len(pool)).astype(int), len(pool) - 1)
            resid[mask, r] = pool[idx]
    row_pts = np.where(band > 0, np.maximum(mean + resid, -3.0), 0.0)

    cols = rows["element"].map(col).to_numpy()
    for r in range(R):
        pts[:, cols[r]] += row_pts[:, r]
        played[:, cols[r]] |= band[:, r] > 0
    return pts, played


def score_lineups(lineups: list[Lineup], elements: list[int], positions: dict[int, str],
                  pts: np.ndarray, played: np.ndarray) -> np.ndarray:
    """Scores for every lineup in every simulation, shape (n_sims, len(lineups))."""
    col = {e: j for j, e in enumerate(elements)}
    n = pts.shape[0]
    out = np.zeros((n, len(lineups)))
    for li, lu in enumerate(lineups):
        if lu.bench_boost:  # all 15 count, no auto-subs needed
            total = pts[:, [col[p] for p in lu.xi + lu.bench]].sum(axis=1)
        else:
            xi_cols = [col[p] for p in lu.xi]
            xi_pos = np.array([POS_IDX[positions[p]] for p in lu.xi])
            in_team = played[:, xi_cols].copy()  # starters who count
            total = (pts[:, xi_cols] * in_team).sum(axis=1)
            replaced = np.zeros((n, len(lu.xi)), dtype=bool)
            counts = np.tile(np.bincount(xi_pos, minlength=4), (n, 1))
            for b in lu.bench:
                bc, bpos = col[b], POS_IDX[positions[b]]
                avail = played[:, bc].copy()
                for j, sp in enumerate(xi_pos):
                    if (bpos == 0) != (sp == 0):  # GK only swaps with GK
                        continue
                    ok = avail & ~played[:, xi_cols[j]] & ~replaced[:, j]
                    if sp != bpos:
                        ok &= (counts[:, sp] - 1 >= MIN_COUNT[sp]) & (counts[:, bpos] + 1 <= MAX_COUNT[bpos])
                    if not ok.any():
                        continue
                    total += np.where(ok, pts[:, bc], 0.0)
                    replaced[:, j] |= ok
                    counts[:, sp] -= ok
                    counts[:, bpos] += ok
                    avail &= ~ok
        cap_ok = played[:, col[lu.captain]]
        vice_ok = played[:, col[lu.vice]]
        extra = lu.cap_mult - 1
        total += extra * np.where(cap_ok, pts[:, col[lu.captain]], np.where(vice_ok, pts[:, col[lu.vice]], 0.0))
        out[:, li] = total - config.HIT_COST * lu.hits
    return out


def motw_odds(scores: np.ndarray, n_candidates: int) -> pd.DataFrame:
    """For each candidate column (first ``n_candidates``), odds against all rival columns."""
    rivals = scores[:, n_candidates:]
    rows = []
    for i in range(n_candidates):
        me = scores[:, i]
        if rivals.shape[1]:
            best = rivals.max(axis=1)
            rank = 1 + (rivals > me[:, None]).sum(axis=1)
            win_out = (me > best).mean()
            win_any = (me >= best).mean()
            top3 = (rank <= 3).mean()
            med_rank = float(np.median(rank))
        else:
            win_out = win_any = top3 = 1.0
            med_rank = 1.0
        rows.append({"candidate": i, "mean": me.mean(), "p10": np.percentile(me, 10),
                     "p90": np.percentile(me, 90), "p_win": win_any, "p_win_outright": win_out,
                     "p_top3": top3, "median_rank": med_rank})
    return pd.DataFrame(rows)
