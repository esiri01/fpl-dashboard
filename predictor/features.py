"""Feature engineering.

Rule: a feature for gameweek *t* only uses data from gameweeks < *t* (checked by a test).

How it works:
1. Collapse fixtures to one row per (player, gameweek) so a double gameweek can't leak its
   first match into its second.
2. Rolling sums over the player's last N gameweeks -> per-fixture and per-90 rates. This
   "state" describes the player *after* each gameweek.
3. Every fixture row is joined to the latest state from a strictly earlier gameweek
   (``merge_asof(..., allow_exact_matches=False)``). Predictions for future gameweeks use the
   latest state there is.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from predictor import config

PLAYER_STATS = ["minutes", "total_points", "xg", "xa", "xgi", "xgc", "bps", "bonus", "ict",
                "dc", "saves", "clean_sheets", "goals_scored", "assists", "played", "played60"]
POS_CODE = {p: i for i, p in enumerate(config.POSITIONS)}


def _roll_sum(df: pd.DataFrame, keys: list[str], cols: list[str], w: int) -> pd.DataFrame:
    """Sum of the last ``w`` rows (including the current one) within each group."""
    cs = df.groupby(keys, sort=False)[cols].cumsum()
    prev = cs.groupby([df[k] for k in keys], sort=False).shift(w).fillna(0)
    return cs - prev


def _ratio(num: pd.Series, den: pd.Series, scale: float = 1.0) -> pd.Series:
    return (num / den.where(den > 0)) * scale


# ------------------------------------------------------------------ player state
def player_gw_table(hist: pd.DataFrame) -> pd.DataFrame:
    """One row per (season, element, gw)."""
    h = hist.copy()
    h["played"] = (h["minutes"] > 0).astype(int)
    h["played60"] = (h["minutes"] >= 60).astype(int)
    h["n_fix"] = 1
    h = h.sort_values(["season", "element", "kickoff_time"])
    agg = {c: "sum" for c in [*PLAYER_STATS, "n_fix"]}
    agg.update({"team_id": "last", "position": "last", "value": "last", "selected": "last",
                "name": "last", "minutes_last": "last"})
    h["minutes_last"] = h["minutes"]
    g = h.groupby(["season", "element", "gw"], sort=True).agg(agg).reset_index()
    # Stats a season didn't record (xG before 2022-23, defensive contributions before
    # 2025-26) must stay unknown, not become zeros.
    missing = hist.groupby("season")[PLAYER_STATS[:-2]].apply(lambda d: d.isna().all())
    for stat in missing.columns:
        seasons = missing.index[missing[stat]]
        g.loc[g["season"].isin(seasons), stat] = np.nan
    return g


def player_state(hist: pd.DataFrame) -> pd.DataFrame:
    """Rolling form for every player after every gameweek they had a fixture."""
    g = player_gw_table(hist).sort_values(["season", "element", "gw"]).reset_index(drop=True)
    keys = ["season", "element"]
    out = g[["season", "element", "gw", "team_id", "position", "name"]].copy()
    out["state_value"] = g["value"]
    out["minutes_last"] = g["minutes_last"]
    out["gws_seen"] = g.groupby(keys).cumcount() + 1
    cols = [*PLAYER_STATS, "n_fix"]
    for w in config.WINDOWS:
        s = _roll_sum(g, keys, cols, w)
        out[f"pts_pf_{w}"] = _ratio(s["total_points"], s["n_fix"])
        out[f"mins_pf_{w}"] = _ratio(s["minutes"], s["n_fix"])
        out[f"start_rate_{w}"] = _ratio(s["played60"], s["n_fix"])
        out[f"appear_rate_{w}"] = _ratio(s["played"], s["n_fix"])
        out[f"bps_pf_{w}"] = _ratio(s["bps"], s["n_fix"])
        out[f"ict_pf_{w}"] = _ratio(s["ict"], s["n_fix"])
        for stat in ("total_points", "xg", "xa", "xgi", "xgc", "dc", "saves", "bonus"):
            out[f"{stat}_p90_{w}"] = _ratio(s[stat], s["minutes"], 90)
    # exponentially weighted points per fixture (recent weeks count more)
    ppf = _ratio(g["total_points"], g["n_fix"])
    out["pts_ewm"] = ppf.groupby([g[k] for k in keys]).transform(lambda x: x.ewm(halflife=3).mean())
    mpf = _ratio(g["minutes"], g["n_fix"])
    out["mins_ewm"] = mpf.groupby([g[k] for k in keys]).transform(lambda x: x.ewm(halflife=2).mean())
    # season-to-date
    cs = g.groupby(keys)[["total_points", "minutes", "n_fix", "xgi"]].cumsum()
    out["season_pts_pf"] = _ratio(cs["total_points"], cs["n_fix"])
    out["season_mins_pf"] = _ratio(cs["minutes"], cs["n_fix"])
    out["season_xgi_p90"] = _ratio(cs["xgi"], cs["minutes"], 90)
    return out


# ------------------------------------------------------------------ team state
def team_fixture_table(hist: pd.DataFrame) -> pd.DataFrame:
    """One row per (season, team, fixture): goals and xG for/against."""
    f = (hist.groupby(["season", "fixture", "team_id"], sort=False)
         .agg(gw=("gw", "first"), opp_id=("opp_id", "first"), kickoff_time=("kickoff_time", "first"),
              gf=("team_goals", "first"), ga=("opp_goals", "first"), xgf=("xg", "sum"),
              xg_known=("xg", lambda s: s.notna().any()))
         .reset_index())
    f.loc[~f["xg_known"], "xgf"] = np.nan
    opp = f[["season", "fixture", "team_id", "xgf"]].rename(columns={"team_id": "opp_id", "xgf": "xga"})
    f = f.merge(opp, on=["season", "fixture", "opp_id"], how="left")
    f["cs"] = (f["ga"] == 0).astype(float)
    return f.drop(columns="xg_known")


def team_state(hist: pd.DataFrame) -> pd.DataFrame:
    """Rolling attack/defence per team after every gameweek."""
    f = team_fixture_table(hist)
    g = (f.groupby(["season", "team_id", "gw"]).agg(gf=("gf", "sum"), ga=("ga", "sum"), xgf=("xgf", "sum"),
                                                     xga=("xga", "sum"), cs=("cs", "sum"),
                                                     n=("fixture", "count"))
         .reset_index().sort_values(["season", "team_id", "gw"]).reset_index(drop=True))
    s = _roll_sum(g, ["season", "team_id"], ["gf", "ga", "xgf", "xga", "cs", "n"], config.TEAM_WINDOW)
    out = g[["season", "team_id", "gw"]].copy()
    for c in ("gf", "ga", "xgf", "xga", "cs"):
        out[f"t_{c}"] = _ratio(s[c], s["n"])
    return out


def team_prior(hist: pd.DataFrame) -> pd.DataFrame:
    """Previous season's per-game goals for/against per team (promoted teams -> NaN)."""
    f = team_fixture_table(hist)
    seasons = sorted(f["season"].unique())
    s = f.groupby(["season", "team_id"]).agg(prior_t_gf=("gf", "mean"), prior_t_ga=("ga", "mean")).reset_index()
    nxt = {a: b for a, b in zip(seasons, seasons[1:], strict=False)}
    s["season"] = s["season"].map(nxt)
    return s.dropna(subset=["season"])


def player_prior(hist: pd.DataFrame) -> pd.DataFrame:
    """Previous season's summary per player name (cold start for early gameweeks)."""
    seasons = sorted(hist["season"].unique())
    s = (hist.groupby(["season", "name"])
         .agg(m=("minutes", "sum"), p=("total_points", "sum"), x=("xgi", "sum"), n=("fixture", "nunique"))
         .reset_index())
    s["prior_pts_p90"] = _ratio(s["p"], s["m"], 90)
    s["prior_xgi_p90"] = _ratio(s["x"], s["m"], 90)
    s["prior_mins_pf"] = _ratio(s["m"], s["n"])
    s["prior_pts_pf"] = _ratio(s["p"], s["n"])
    nxt = {a: b for a, b in zip(seasons, seasons[1:], strict=False)}
    s["season"] = s["season"].map(nxt)
    return s.dropna(subset=["season"])[["season", "name", "prior_pts_p90", "prior_xgi_p90",
                                        "prior_mins_pf", "prior_pts_pf"]]


# ------------------------------------------------------------------ assembling rows
STATE_FEATURES: list[str] = []  # filled below


def _state_cols(ps: pd.DataFrame) -> list[str]:
    return [c for c in ps.columns if c not in ("season", "element", "gw", "team_id", "position", "name")]


def _attach(rows: pd.DataFrame, ps: pd.DataFrame, ts: pd.DataFrame, tp: pd.DataFrame,
            pp: pd.DataFrame, asof_col: str = "gw") -> pd.DataFrame:
    """Join player/team state (from strictly earlier GWs) and priors onto fixture rows."""
    rows = rows.copy()
    rows["_t"] = rows[asof_col].astype(int)
    rows = rows.sort_values("_t")
    ps = ps.rename(columns={"gw": "_t"}).drop(columns=["team_id", "position", "name"]).sort_values("_t")
    rows = pd.merge_asof(rows, ps, on="_t", by=["season", "element"], allow_exact_matches=False)
    for side, key in (("own", "team_id"), ("opp", "opp_id")):
        t = ts.rename(columns={"gw": "_t", "team_id": key}).sort_values("_t")
        t = t.rename(columns={c: f"{side}_{c}" for c in t.columns if c.startswith("t_")})
        rows = pd.merge_asof(rows.sort_values("_t"), t, on="_t", by=["season", key],
                             allow_exact_matches=False)
        p = tp.rename(columns={"team_id": key, "prior_t_gf": f"{side}_prior_gf", "prior_t_ga": f"{side}_prior_ga"})
        rows = rows.merge(p, on=["season", key], how="left")
    rows = rows.merge(pp, on=["season", "name"], how="left")
    rows["pos_code"] = rows["position"].map(POS_CODE)
    rows["home"] = rows["was_home"].astype(int)
    rows["n_fix_gw"] = rows.groupby(["season", "element", "gw"])["fixture"].transform("count")
    # attack vs defence match-ups: team's scoring form against opponent's conceding form
    rows["att_matchup"] = rows["own_t_xgf"].fillna(rows["own_t_gf"]) + rows["opp_t_xga"].fillna(rows["opp_t_ga"])
    rows["def_matchup"] = rows["own_t_xga"].fillna(rows["own_t_ga"]) + rows["opp_t_xgf"].fillna(rows["opp_t_gf"])
    return rows.drop(columns="_t")


def feature_columns(df: pd.DataFrame) -> list[str]:
    base = ["pos_code", "home", "value", "gw", "n_fix_gw", "gws_seen", "minutes_last", "pts_ewm",
            "mins_ewm", "season_pts_pf", "season_mins_pf", "season_xgi_p90", "att_matchup", "def_matchup",
            "prior_pts_p90", "prior_xgi_p90", "prior_mins_pf", "prior_pts_pf",
            "own_prior_gf", "own_prior_ga", "opp_prior_gf", "opp_prior_ga", "price_change"]
    rolling = [c for c in df.columns if any(c.endswith(f"_{w}") for w in config.WINDOWS)]
    team = [c for c in df.columns if c.startswith(("own_t_", "opp_t_"))]
    return [c for c in base + rolling + team if c in df.columns]


def _price_change(rows: pd.DataFrame) -> pd.Series:
    return rows["value"] - rows["state_value"]


def minutes_band(minutes: pd.Series) -> pd.Series:
    """0 = didn't play, 1 = 1-59 minutes, 2 = 60+."""
    return pd.Series(np.select([minutes >= 60, minutes > 0], [2, 1], 0), index=minutes.index)


def training_frame(hist: pd.DataFrame) -> pd.DataFrame:
    """Every historical fixture row with leak-free features and targets."""
    ps, ts = player_state(hist), team_state(hist)
    tp, pp = team_prior(hist), player_prior(hist)
    rows = hist.copy()
    rows = _attach(rows, ps, ts, tp, pp)
    rows["price_change"] = _price_change(rows)
    rows["band"] = minutes_band(rows["minutes"])
    return rows.sort_values(["season", "gw", "element"]).reset_index(drop=True)


def prediction_frame(hist: pd.DataFrame, upcoming: pd.DataFrame, players: pd.DataFrame,
                     season: str) -> pd.DataFrame:
    """Feature rows for future fixtures.

    ``upcoming``: team-view fixtures (team_id, opp_id, was_home, event, fixture[, fdr]).
    ``players``: current players (element, name, position, team_id, price).
    State comes from the latest gameweek available in ``hist``.
    """
    ps, ts = player_state(hist), team_state(hist)
    tp, pp = team_prior(hist), player_prior(hist)
    rows = players[["element", "name", "position", "team_id", "price"]].merge(
        upcoming[["team_id", "opp_id", "was_home", "event", "fixture"]], on="team_id", how="inner")
    rows = rows.rename(columns={"event": "gw", "price": "value"})
    rows["season"] = season
    # Future rows may sit several GWs ahead; asof joins use the latest state before each GW.
    rows = _attach(rows, ps, ts, tp, pp)
    rows["price_change"] = _price_change(rows)
    return rows.reset_index(drop=True)
