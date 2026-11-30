"""The weekly plan: transfers, XI, captain, chips and Manager-of-the-Week odds."""

from __future__ import annotations

import logging
from dataclasses import asdict

import numpy as np
import pandas as pd

from fpl import config as fpl_config
from fpl.api import FPLClient
from predictor import config, optimize
from predictor.data import history, live
from predictor.features import prediction_frame
from predictor.league import effective_ownership, lineup_from_picks
from predictor.models import PointsModel
from predictor.optimize import Solution
from predictor.simulate import Lineup, motw_odds, score_lineups, simulate_points

log = logging.getLogger(__name__)

CHIP_LABEL = {"bboost": "Bench Boost", "3xc": "Triple Captain", "freehit": "Free Hit", "wildcard": "Wildcard"}


# ------------------------------------------------------------------ predictions
def predict_upcoming(model: PointsModel, hist: pd.DataFrame, players: pd.DataFrame,
                     fixtures: pd.DataFrame, gw: int, horizon: int, season: str) -> pd.DataFrame:
    """Per-fixture predictions for GWs gw..gw+horizon-1, with injury/doubt adjustments."""
    tfx = live.team_fixtures(fixtures)
    upcoming = tfx[tfx["event"].between(gw, gw + horizon - 1)]
    rows = prediction_frame(hist, upcoming, players, season)
    pred = model.predict(rows)
    out = rows[["element", "gw", "fixture", "team_id", "opp_id", "was_home", "position"]].join(pred)
    out = out.join(rows[["pts_pf_5", "xgi_p90_5", "mins_pf_5"]])
    chance = out["element"].map(players.set_index("element")["chance"])
    status = out["element"].map(players.set_index("element")["status"])
    k = out["gw"] - gw
    scale = np.array([optimize.decay_availability(c, int(kk)) for c, kk in zip(chance, k, strict=False)])
    scale = np.where(status.isin(["u", "n"]), 0.0, scale)  # left the club / not available
    for col in ("p1", "p2", "ev"):
        out[col] = out[col] * scale
    out["p0"] = 1 - out["p1"] - out["p2"]
    return out


def ev_table(players: pd.DataFrame, pred: pd.DataFrame, gw: int, horizon: int) -> tuple[pd.DataFrame, list[str]]:
    cols = [f"ev{k}" for k in range(horizon)]
    per_gw = pred.groupby(["element", "gw"])["ev"].sum().unstack(fill_value=0.0)
    P = players.copy()
    for k in range(horizon):
        P[cols[k]] = P["element"].map(per_gw[gw + k] if (gw + k) in per_gw else {}).fillna(0.0)
    P["can_start"] = optimize.availability_ok(P["chance"], P["status"])
    return P, cols


# ------------------------------------------------------------------ explanations
def reasons(pid: int, pred: pd.DataFrame, gw: int, teams: dict[int, str], eo: dict[int, float]) -> list[str]:
    rows = pred[(pred["element"] == pid) & (pred["gw"] == gw)]
    if rows.empty:
        return ["No fixture next gameweek"]
    out = []
    fx = ", ".join(f"{teams.get(int(r.opp_id), r.opp_id)} ({'H' if r.was_home else 'A'})" for r in rows.itertuples())
    out.append(("2 fixtures: " if len(rows) > 1 else "Fixture: ") + fx)
    r = rows.iloc[0]
    if pd.notna(r["xgi_p90_5"]) and r["position"] in ("MID", "FWD"):
        out.append(f"xGI {r['xgi_p90_5']:.2f}/90 over last 5")
    elif pd.notna(r["pts_pf_5"]):
        out.append(f"{r['pts_pf_5']:.1f} pts/match over last 5")
    out.append(f"{rows['p2'].mean():.0%} chance of 60+ mins · {eo.get(pid, 0):.0%} of league rivals start him")
    return out


# ------------------------------------------------------------------ main entry
def lineup_of(sol: Solution, name: str, chip: str | None = None) -> Lineup:
    return Lineup(name=name, xi=sol.xi, bench=sol.bench, captain=sol.captain, vice=sol.vice,
                  cap_mult=3 if chip == "3xc" else 2, bench_boost=chip == "bboost", hits=sol.hits)


def recommend(entry: int, league_id: str = config.DEFAULT_LEAGUE_ID, mode: str = "balanced",
              horizon: int = config.HORIZON, free_transfers: int | None = None, max_hits: int = 1,
              client: FPLClient | None = None, n_sims: int = config.N_SIMS,
              season: str = config.CURRENT_SEASON, use_cache: bool = True) -> dict:
    client = client or FPLClient(fixtures_dir=fpl_config.get_fixtures_dir())
    model = PointsModel.load()
    boot = client.bootstrap()
    fixtures = live.fixtures_frame(client.fixtures())
    nxt = live.next_gameweek(boot)
    gw, last_gw = int(nxt["id"]), int(nxt["id"]) - 1
    players = live.players_frame(boot)
    teams = live.teams_frame(boot)
    team_short = dict(zip(teams["id"], teams["short_name"], strict=False))
    names = dict(zip(players["element"], players["web_name"], strict=False))
    positions = dict(zip(players["element"], players["position"], strict=False))

    past = history.load_history()
    past = past[past["season"] != season]
    cur = live.current_history(client, boot, fixtures, season, use_cache=use_cache)
    hist = pd.concat([past, cur], ignore_index=True)

    pred = predict_upcoming(model, hist, players, fixtures, gw, horizon, season)
    P, ev_cols = ev_table(players, pred, gw, horizon)

    me = live.load_my_team(client, entry, last_gw, gw, boot)
    ft = free_transfers if free_transfers is not None else me.free_transfers
    rival_picks = live.load_rivals(client, league_id, last_gw, exclude=entry)
    rivals = [lu for e, p in rival_picks.items()
              if (lu := lineup_from_picks(p.get("manager", str(e)), p, positions)) is not None]
    eo, eo_cap = effective_ownership(rivals)

    pool = optimize.prune(P, ev_cols, set(me.squad))
    common = dict(squad=me.squad, sell_price=me.selling_price, bank=me.bank, free_transfers=ft)
    cands = optimize.top_k(pool, ev_cols, k=config.TOP_K, max_hits=max_hits, **common)
    base = cands[0]
    for i, s in enumerate(cands):
        s.label = "Max expected points" if i == 0 else f"EV alternative {i}"
    for lam in config.EO_TILTS:
        t = optimize.tilted(pool, ev_cols, base, eo, eo_cap, lam, **common)
        t.label = f"Differential tilt {lam:g}"
        cands.append(t)
    cands = optimize.unique(cands)

    chips = []
    for chip in me.chips_available:
        if chip not in CHIP_LABEL:
            continue
        cs = optimize.solve(pool, ev_cols, chip=chip, max_hits=None if chip in ("wildcard", "freehit") else max_hits,
                            **common)
        cs.label = CHIP_LABEL[chip]
        chips.append((chip, cs, cs.objective - base.objective))

    # ---- Monte Carlo
    lineups = [lineup_of(s, s.label) for s in cands] + [lineup_of(s, s.label, c) for c, s, _ in chips]
    n_c = len(lineups)
    all_lineups = lineups + rivals
    elements = sorted({p for lu in all_lineups for p in lu.xi + lu.bench})
    dist = pred[pred["gw"] == gw]
    pts, played = simulate_points(dist, model.residuals, elements, n_sims=n_sims)
    scores = score_lineups(all_lineups, elements, positions, pts, played)
    odds = motw_odds(scores, n_c)
    odds["label"] = [lu.name for lu in lineups]
    odds["ev"] = [s.ev for s in cands] + [s.ev for _, s, _ in chips]

    plan_odds = odds.iloc[: len(cands)]
    if mode == "season":
        pick = 0
    elif mode == "motw":
        pick = int(plan_odds["p_win"].idxmax())
    else:
        ok = plan_odds[plan_odds["ev"] >= base.ev - config.BALANCED_EV_WINDOW]
        pick = int(ok["p_win"].idxmax())
    chosen = cands[pick]

    # captain table for the chosen XI
    cap_options = sorted(chosen.xi, key=lambda p: -P.set_index("element").at[p, ev_cols[0]])[:5]
    cap_lineups = [Lineup(f"C {names[c]}", chosen.xi, chosen.bench, c,
                          chosen.vice if chosen.vice != c else chosen.captain, hits=chosen.hits)
                   for c in cap_options]
    cap_scores = score_lineups(cap_lineups + rivals, elements, positions, pts, played)
    cap_odds = motw_odds(cap_scores, len(cap_lineups))
    ev_next = P.set_index("element")[ev_cols[0]]

    def player(p: int) -> dict:
        return {"id": int(p), "name": names.get(p, str(p)), "position": positions.get(p),
                "team": team_short.get(int(P.set_index("element").at[p, "team_id"]), ""),
                "price": float(P.set_index("element").at[p, "price"]) / 10, "ev": round(float(ev_next.get(p, 0)), 2),
                "league_eo": round(eo.get(p, 0.0), 2)}

    def plan(s: Solution, row: pd.Series) -> dict:
        return {"label": s.label, "ev": round(s.ev, 1), "p_win": round(float(row["p_win"]), 3),
                "p_top3": round(float(row["p_top3"]), 3), "captain": names.get(s.captain),
                "transfers_in": [names.get(p) for p in s.buys], "transfers_out": [names.get(p) for p in s.sells],
                "hits": s.hits}

    alternatives = {"safer": plan(cands[0], odds.iloc[0])}
    bal_ok = plan_odds[plan_odds["ev"] >= base.ev - config.BALANCED_EV_WINDOW]
    alternatives["balanced"] = plan(cands[int(bal_ok["p_win"].idxmax())], odds.iloc[int(bal_ok["p_win"].idxmax())])
    alternatives["aggressive"] = plan(cands[int(plan_odds["p_win"].idxmax())], odds.iloc[int(plan_odds["p_win"].idxmax())])

    chip_rows = []
    for j, (chip, cs, gain) in enumerate(chips):
        row = odds.iloc[len(cands) + j]
        chip_rows.append({"chip": CHIP_LABEL[chip], "code": chip, "ev_gain_over_horizon": round(gain, 1),
                          "ev_next_gw": round(cs.ev, 1), "p_win": round(float(row["p_win"]), 3),
                          "suggest": bool(gain >= config.CHIP_THRESHOLDS.get(chip, 99))})

    warnings = []
    for p in chosen.xi:
        r = players.set_index("element").loc[p]
        if pd.notna(r["chance"]) and r["chance"] < 100:
            warnings.append(f"{names[p]}: {int(r['chance'])}% chance of playing — {r['news']}")
        if ev_next.get(p, 0) == 0:
            warnings.append(f"{names[p]}: no fixture next gameweek")

    pick_row = odds.iloc[pick]
    report = {
        "gameweek": gw,
        "deadline": nxt.get("deadline_time"),
        "generated_at": pd.Timestamp.now(tz="UTC").isoformat(timespec="seconds"),
        "entry": entry,
        "league_id": str(league_id),
        "mode": mode,
        "horizon": horizon,
        "free_transfers": ft,
        "bank": me.bank / 10,
        "rivals_simulated": len(rivals),
        "transfers": {
            "out": [player(p) for p in chosen.sells],
            "in": [{**player(p), "reasons": reasons(p, pred, gw, team_short, eo)} for p in chosen.buys],
            "hits": chosen.hits, "bank_after": chosen.bank_after / 10,
        },
        "starting_xi": [player(p) for p in sorted(chosen.xi, key=lambda p: config.POSITIONS.index(positions[p]))],
        "bench": [player(p) for p in chosen.bench],
        "captain": {**player(chosen.captain), "reasons": reasons(chosen.captain, pred, gw, team_short, eo)},
        "vice_captain": player(chosen.vice),
        "expected_points": round(chosen.ev, 1),
        "p_win_motw": round(float(pick_row["p_win"]), 3),
        "p_win_outright": round(float(pick_row["p_win_outright"]), 3),
        "p_top3": round(float(pick_row["p_top3"]), 3),
        "score_range_p10_p90": [round(float(pick_row["p10"])), round(float(pick_row["p90"]))],
        "captain_options": [
            {"name": names[c], "ev": round(float(ev_next.get(c, 0)), 2), "league_cap_share": round(eo_cap.get(c, 0), 2),
             "p_win": round(float(cap_odds.at[i, "p_win"]), 3)} for i, c in enumerate(cap_options)],
        "alternatives": alternatives,
        "chips": chip_rows,
        "warnings": warnings,
        "later_gameweeks": [{"gw": gw + 1 + j, "transfers_in": [names.get(p) for p in pl["buys"]],
                             "transfers_out": [names.get(p) for p in pl["sells"]],
                             "captain": names.get(pl["captain"]), "ev": round(pl["ev"], 1)}
                            for j, pl in enumerate(chosen.plan)],
        "notes": ["Rivals are simulated with last gameweek's team and captain (their new picks are hidden until the deadline).",
                  "Free transfers are estimated; pass --free-transfers if the number is wrong."],
        "model": model.meta,
    }
    preds = pred.assign(name=pred["element"].map(names))
    return {"report": report, "predictions": preds, "candidates": [asdict(c) for c in cands]}
