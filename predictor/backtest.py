"""Walk-forward backtests.

1. Prediction quality: retrain every few GWs on everything before, predict the next GWs.
2. Decision quality: let the optimizer manage a team for a whole past season (from £100m,
   1-week horizon, no chips) using each prediction source, and score it with actual points.
"""

from __future__ import annotations

import logging

import numpy as np
import pandas as pd
from scipy.stats import spearmanr

from predictor import config, optimize
from predictor.models import PointsModel

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ 1. predictions
def walk_forward(tf: pd.DataFrame, season: str, step: int = 4) -> pd.DataFrame:
    """Out-of-fold predictions for every fixture row of ``season``."""
    out = []
    last = int(tf.loc[tf["season"] == season, "gw"].max())
    for start in range(1, last + 1, step):
        train = tf[(tf["season"] < season) | ((tf["season"] == season) & (tf["gw"] < start))]
        test = tf[(tf["season"] == season) & tf["gw"].between(start, start + step - 1)]
        if test.empty:
            continue
        model = PointsModel.fit(train)
        out.append(test.join(model.predict(test)))
        log.info("walk-forward %s GW%d-%d", season, start, start + step - 1)
    return pd.concat(out)


def player_gw(scored: pd.DataFrame) -> pd.DataFrame:
    """One row per (player, GW) with actuals and every prediction source."""
    g = (scored.groupby(["element", "gw"])
         .agg(actual=("total_points", "sum"), minutes=("minutes", "sum"), model=("ev", "sum"),
              fpl_xp=("xp", "first"), r5=("pts_pf_5", "first"), n_fix=("fixture", "size"),
              position=("position", "first"), team_id=("team_id", "last"), price=("value", "last"),
              name=("name", "first"))
         .reset_index())
    g["rolling_5"] = g["r5"].fillna(0) * g["n_fix"]
    return g.drop(columns="r5")


SOURCES = {"model": "Our model", "fpl_xp": "FPL xP (recorded after the GW, not a fair test)",
           "rolling_5": "Rolling 5-GW average"}


def prediction_metrics(pg: pd.DataFrame) -> pd.DataFrame:
    rows = []
    played = pg[pg["minutes"] > 0]
    for col, label in SOURCES.items():
        if pg[col].isna().all():
            continue
        top = pg.sort_values(col, ascending=False).groupby("gw").head(50)
        rows.append({
            "source": label,
            "MAE (all players)": (pg["actual"] - pg[col]).abs().mean(),
            "MAE (players who played)": (played["actual"] - played[col]).abs().mean(),
            "RMSE (played)": np.sqrt(((played["actual"] - played[col]) ** 2).mean()),
            "Rank corr. (played)": spearmanr(played["actual"], played[col], nan_policy="omit")[0],
            "Avg actual pts of weekly top-50 picks": top["actual"].mean(),
        })
    return pd.DataFrame(rows)


def by_position(pg: pd.DataFrame) -> pd.DataFrame:
    played = pg[pg["minutes"] > 0]
    return (played.assign(err=(played["actual"] - played["model"]).abs())
            .groupby("position")["err"].mean().reindex(config.POSITIONS).rename("MAE (model, played)")
            .to_frame())


def calibration(pg: pd.DataFrame) -> pd.DataFrame:
    df = pg[pg["model"] > 0.5].copy()
    df["decile"] = pd.qcut(df["model"], 10, labels=False, duplicates="drop")
    return df.groupby("decile").agg(predicted=("model", "mean"), actual=("actual", "mean")).reset_index()


# ------------------------------------------------------------------ 2. decisions
def score_actual(xi: list[int], bench: list[int], captain: int, vice: int, pts: dict, mins: dict,
                 pos: dict) -> int:
    """Real FPL score with simple auto-subs and vice-captain cover."""
    team = list(xi)
    for sub in bench:
        if mins.get(sub, 0) == 0:
            continue
        for i, starter in enumerate(team):
            if mins.get(starter, 0) > 0:
                continue
            if (pos[sub] == "GK") != (pos[starter] == "GK"):
                continue
            trial = team[:i] + [sub] + team[i + 1:]
            counts = pd.Series([pos[p] for p in trial]).value_counts()
            if all(counts.get(p, 0) >= config.XI_MIN[p] for p in config.POSITIONS):
                team = trial
                break
    cap = captain if mins.get(captain, 0) > 0 else (vice if mins.get(vice, 0) > 0 else None)
    return int(sum(pts.get(p, 0) for p in team) + (pts.get(cap, 0) if cap else 0))


def season_sim(pg: pd.DataFrame, source: str, max_hits: int = 1) -> pd.DataFrame:
    """Manage a team all season with one prediction source. Returns points per GW."""
    gws = sorted(pg["gw"].unique())
    last_price = {}
    squad, buy_price, bank, ft = None, {}, config.BUDGET_TENTHS, 1
    rows = []
    for gw in gws:
        week = pg[pg["gw"] == gw]
        last_price.update(dict(zip(week["element"], week["price"], strict=False)))
        info = pg[pg["gw"] <= gw].groupby("element").agg(position=("position", "last"),
                                                         team_id=("team_id", "last"))
        universe = set(week["element"]) | set(squad or [])
        P = info.loc[sorted(universe)].reset_index()
        P["price"] = P["element"].map(last_price).astype(int)
        P["ev0"] = P["element"].map(dict(zip(week["element"], week[source], strict=False))).fillna(0)
        P["can_start"] = True
        P = optimize.prune(P, ["ev0"], set(squad or []))
        sell = {p: optimize.selling_price_rule(buy_price[p], last_price[p]) for p in (squad or [])}
        sol = optimize.solve(P, ["ev0"], squad=squad, sell_price=sell, bank=bank, free_transfers=ft,
                             max_hits=None if squad is None else max_hits)
        pts = dict(zip(week["element"], week["actual"], strict=False))
        mins = dict(zip(week["element"], week["minutes"], strict=False))
        pos = dict(zip(P["element"], P["position"], strict=False))
        gross = score_actual(sol.xi, sol.bench, sol.captain, sol.vice, pts, mins, pos)
        rows.append({"gw": gw, "source": source, "points": gross - config.HIT_COST * sol.hits,
                     "hits": sol.hits, "transfers": len(sol.buys) if squad else 0, "predicted": sol.ev})
        for p in sol.buys:
            buy_price[p] = last_price[p]
        if squad is not None:
            fu = len(sol.buys) - sol.hits
            ft = min(config.MAX_FREE_TRANSFERS, ft - fu + 1)
        squad, bank = sol.squad, sol.bank_after
    return pd.DataFrame(rows)
