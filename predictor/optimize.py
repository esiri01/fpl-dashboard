"""Squad, transfer, starting XI and captain optimizer (integer linear programme, PuLP + HiGHS).

Think of it as load planning: fit the most expected points into a £100m squad while respecting
every FPL rule, over the next few gameweeks at once so a one-week gamble doesn't wreck the next.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pulp

from predictor import config


@dataclass
class Solution:
    squad: list[int]                 # 15 player IDs for the next GW
    xi: list[int]                    # 11 starters
    bench: list[int]                 # 4, in auto-sub order (GK first)
    captain: int
    vice: int
    buys: list[int]
    sells: list[int]
    hits: int
    chip: str | None
    ev: float                        # expected points next GW (after hits)
    objective: float                 # horizon objective
    bank_after: int
    plan: list[dict] = field(default_factory=list)  # later GWs in the horizon
    label: str = ""

    def key(self) -> tuple:
        return (tuple(sorted(self.xi)), self.captain, tuple(sorted(self.buys)))


def _solver(time_limit: int = 60):
    """HiGHS if installed (faster), otherwise the CBC solver bundled with PuLP."""
    if "HiGHS" in pulp.listSolvers(onlyAvailable=True):
        return pulp.HiGHS(msg=False, timeLimit=time_limit)
    return pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit)


def prune(players: pd.DataFrame, ev_cols: list[str], keep: set[int], per_pos: int = 60,
          cheap: int = 8) -> pd.DataFrame:
    """Keep the useful candidates: current squad, best by EV per position, plus cheapest enablers."""
    score = players[ev_cols].sum(axis=1)
    idx = set(players.index[players["element"].isin(keep)])
    for pos in config.POSITIONS:
        sub = players[players["position"] == pos]
        idx |= set(score[sub.index].nlargest(per_pos).index)
        idx |= set(sub.nsmallest(cheap, "price").index)
    return players.loc[sorted(idx)].reset_index(drop=True)


def solve(
    players: pd.DataFrame,
    ev_cols: list[str],
    squad: list[int] | None = None,
    sell_price: dict[int, int] | None = None,
    bank: int = config.BUDGET_TENTHS,
    free_transfers: int = 1,
    chip: str | None = None,
    discount: float = config.DISCOUNT,
    xi_weight: dict[int, float] | None = None,
    cap_weight: dict[int, float] | None = None,
    exclude: list[tuple[set[int], int]] | None = None,
    max_transfers: int | None = None,
    max_hits: int | None = None,
    new_buys_outside: tuple[set[int], int] | None = None,
    time_limit: int = 60,
) -> Solution:
    """Best plan over the horizon given by ``ev_cols`` (one expected-points column per GW).

    ``players`` needs: element, position, team_id, price, ``ev_cols``, can_start (bool, next GW).
    ``squad=None`` builds a squad from scratch with ``bank`` as the budget.
    ``xi_weight`` / ``cap_weight`` multiply next-GW points (used by the Manager-of-the-Week tilt).
    ``exclude``: (XI set, captain) pairs already found — force something different.
    ``new_buys_outside``: (allowed buys, n) — at most n next-GW buys outside the allowed set.
    """
    P = players.reset_index(drop=True)
    ids = P["element"].astype(int).tolist()
    K = len(ev_cols)
    rng = range(len(ids))
    ks = range(K)
    fresh = squad is None
    init = {p: (0 if fresh else int(p in squad)) for p in ids}
    sell_price = sell_price or {}
    price = dict(zip(ids, P["price"].astype(int), strict=False))
    sellp = {p: sell_price.get(p, price[p]) if init[p] else price[p] for p in ids}
    ev = {(i, k): float(P.at[i, ev_cols[k]]) for i in rng for k in ks}
    pos = P["position"].tolist()
    club = P["team_id"].tolist()
    can_start = P["can_start"].astype(bool).tolist() if "can_start" in P else [True] * len(ids)
    xi_weight = xi_weight or {}
    cap_weight = cap_weight or {}

    m = pulp.LpProblem("fpl", pulp.LpMaximize)
    B = pulp.LpBinary
    s = pulp.LpVariable.dicts("s", (rng, ks), cat=B)
    x = pulp.LpVariable.dicts("x", (rng, ks), cat=B)
    c = pulp.LpVariable.dicts("c", (rng, ks), cat=B)
    v = pulp.LpVariable.dicts("v", (rng, ks), cat=B)
    b = pulp.LpVariable.dicts("b", (rng, ks), cat=B)
    o = pulp.LpVariable.dicts("o", (rng, ks), cat=B)
    hits = pulp.LpVariable.dicts("h", ks, lowBound=0, cat=pulp.LpInteger)
    ft = pulp.LpVariable.dicts("ft", ks, lowBound=0, upBound=config.MAX_FREE_TRANSFERS, cat=pulp.LpInteger)
    fu = pulp.LpVariable.dicts("fu", ks, lowBound=0, cat=pulp.LpInteger)
    money = pulp.LpVariable.dicts("bank", ks, lowBound=0)

    free_gw1 = fresh or chip in ("wildcard", "freehit")
    m += ft[0] == free_transfers
    for k in ks:
        # squad continuity (free hit: next GW is a one-off, the GW after reverts to the current squad)
        for i in rng:
            if k == 0:
                prev = init[ids[i]]
            elif chip == "freehit" and k == 1:
                prev = init[ids[i]]
            else:
                prev = s[i][k - 1]
            m += s[i][k] == prev + b[i][k] - o[i][k]
            m += x[i][k] <= s[i][k]
            m += c[i][k] <= x[i][k]
            m += v[i][k] <= x[i][k]
            m += c[i][k] + v[i][k] <= 1
            if k == 0 and not can_start[i]:
                m += x[i][k] == 0
        # money
        prev_money = bank if k == 0 or (chip == "freehit" and k == 1) else money[k - 1]
        m += money[k] == prev_money + pulp.lpSum(sellp[ids[i]] * o[i][k] - price[ids[i]] * b[i][k] for i in rng)
        # squad and XI shape
        m += pulp.lpSum(s[i][k] for i in rng) == 15
        m += pulp.lpSum(x[i][k] for i in rng) == 11
        m += pulp.lpSum(c[i][k] for i in rng) == 1
        m += pulp.lpSum(v[i][k] for i in rng) == 1
        for p in config.POSITIONS:
            members = [i for i in rng if pos[i] == p]
            m += pulp.lpSum(s[i][k] for i in members) == config.SQUAD_QUOTA[p]
            m += pulp.lpSum(x[i][k] for i in members) >= config.XI_MIN[p]
            m += pulp.lpSum(x[i][k] for i in members) <= config.XI_MAX[p]
        for t in set(club):
            m += pulp.lpSum(s[i][k] for i in rng if club[i] == t) <= config.MAX_PER_CLUB
        # transfers and free transfers
        n_buys = pulp.lpSum(b[i][k] for i in rng)
        if k == 0 and free_gw1:
            m += hits[k] == 0
            m += fu[k] == 0
        else:
            m += n_buys == fu[k] + hits[k]
            m += fu[k] <= ft[k]
        if k + 1 < K:
            m += ft[k + 1] <= ft[k] - fu[k] + 1
            m += ft[k + 1] >= 1
    if fresh:
        for i in rng:
            m += o[i][0] == 0

    # Optional limits for alternative plans
    if max_transfers is not None:
        m += pulp.lpSum(b[i][0] for i in rng) <= max_transfers
    if max_hits is not None:
        m += hits[0] <= max_hits
    if new_buys_outside is not None:
        allowed, n = new_buys_outside
        m += pulp.lpSum(b[i][0] for i in rng if ids[i] not in allowed) <= n
    for xi_set, cap in exclude or []:
        m += (pulp.lpSum(x[i][0] for i in rng if ids[i] in xi_set)
              + pulp.lpSum(c[i][0] for i in rng if ids[i] == cap)) <= 11

    # Objective
    obj = []
    for k in ks:
        w = discount ** k
        bench_w = 1.0 if (k == 0 and chip == "bboost") else config.BENCH_WEIGHT
        cap_mult = 2.0 if (k == 0 and chip == "3xc") else 1.0
        for i in rng:
            e = ev[i, k]
            xw = xi_weight.get(ids[i], 1.0) if k == 0 else 1.0
            cw = cap_weight.get(ids[i], 1.0) if k == 0 else 1.0
            obj.append(w * (e * xw * x[i][k] + cap_mult * e * cw * c[i][k] + config.VICE_WEIGHT * e * v[i][k]
                            + bench_w * e * (s[i][k] - x[i][k])))
        obj.append(-w * config.HIT_COST * hits[k])
    m += pulp.lpSum(obj)

    status = m.solve(_solver(time_limit))
    if pulp.LpStatus[status] not in ("Optimal",):
        raise RuntimeError(f"Optimizer status: {pulp.LpStatus[status]}")

    def val(var) -> float:
        return float(var.value() or 0)

    def picked(var, k):
        return [ids[i] for i in rng if val(var[i][k]) > 0.5]

    plans = []
    for k in ks:
        sq, xi = picked(s, k), picked(x, k)
        bench = [p for p in sq if p not in xi]
        bench_gk = [p for p in bench if pos[ids.index(p)] == "GK"]
        bench_out = sorted((p for p in bench if p not in bench_gk), key=lambda p: -ev[ids.index(p), k])
        plans.append({
            "gw_index": k,
            "squad": sq, "xi": xi, "bench": bench_gk + bench_out,
            "captain": picked(c, k)[0], "vice": picked(v, k)[0],
            "buys": picked(b, k), "sells": picked(o, k),
            "hits": int(round(val(hits[k]))), "bank": int(round(val(money[k]))),
            "ev": sum(ev[ids.index(p), k] for p in xi) + cap_mult_for(chip, k) * ev[ids.index(picked(c, k)[0]), k]
            + (sum(ev[ids.index(p), k] for p in bench) if (k == 0 and chip == "bboost") else 0)
            - config.HIT_COST * int(round(val(hits[k]))),
        })
    first = plans[0]
    return Solution(
        squad=first["squad"], xi=first["xi"], bench=first["bench"], captain=first["captain"],
        vice=first["vice"], buys=first["buys"], sells=first["sells"], hits=first["hits"], chip=chip,
        ev=float(first["ev"]), objective=float(pulp.value(m.objective)), bank_after=first["bank"],
        plan=plans[1:],
    )


def cap_mult_for(chip: str | None, k: int) -> float:
    return 2.0 if (k == 0 and chip == "3xc") else 1.0


def top_k(players: pd.DataFrame, ev_cols: list[str], k: int = config.TOP_K, **kwargs) -> list[Solution]:
    """The best plan plus up to k-1 runners-up that differ in the XI or the captain."""
    sols: list[Solution] = []
    exclude: list[tuple[set[int], int]] = list(kwargs.pop("exclude", []) or [])
    for _ in range(k):
        try:
            sol = solve(players, ev_cols, exclude=exclude, **kwargs)
        except RuntimeError:
            break
        sols.append(sol)
        exclude.append((set(sol.xi), sol.captain))
    return sols


def tilted(players: pd.DataFrame, ev_cols: list[str], base: Solution, eo: dict[int, float],
           eo_cap: dict[int, float], lam: float, **kwargs) -> Solution:
    """A Manager-of-the-Week variant: next-GW points from players your rivals also own count less.

    Transfers are held to the base plan's count and hits, with at most one different buy.
    """
    xi_w = {p: max(0.0, 1 - lam * min(eo.get(p, 0.0), 1.0)) for p in players["element"]}
    cap_w = {p: max(0.0, 1 - lam * min(eo_cap.get(p, 0.0), 1.0)) for p in players["element"]}
    return solve(players, ev_cols, xi_weight=xi_w, cap_weight=cap_w, max_transfers=len(base.buys),
                 max_hits=base.hits, new_buys_outside=(set(base.buys), 1), **kwargs)


def unique(solutions: list[Solution]) -> list[Solution]:
    seen, out = set(), []
    for s in solutions:
        if s.key() not in seen:
            seen.add(s.key())
            out.append(s)
    return out


def selling_price_rule(buy: int, now: int) -> int:
    """FPL sell-on rule: keep half of any rise (rounded down); a fall costs you in full."""
    return buy + (now - buy) // 2 if now > buy else now


def availability_ok(chance: pd.Series, status: pd.Series) -> pd.Series:
    """Can start next GW: not injured/suspended and chance of playing above the cut-off."""
    bad_status = status.isin(["i", "s", "u", "n"])
    low = chance.notna() & (chance <= config.UNAVAILABLE_BELOW)
    return ~(bad_status | low)


def decay_availability(chance: float, k: int) -> float:
    """Scale for GW k ahead (0 = next GW): doubts fade as the weeks pass."""
    if np.isnan(chance):
        return 1.0
    c = chance / 100
    return 1 - (1 - c) * (0.5 ** k)
