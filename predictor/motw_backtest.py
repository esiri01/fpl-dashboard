"""Manager-of-the-Week backtest for the current season (needs the live FPL API).

For each finished gameweek: take *your actual squad* that week, let the engine pick the XI and
captain (no transfers) using only data from before that deadline, score it with the real
points, and compare with the real league scores that week.
"""

from __future__ import annotations

import pandas as pd

from fpl import config as fpl_config
from fpl.api import FPLClient, fetch_many
from predictor import config, optimize
from predictor.backtest import score_actual
from predictor.data import history, live
from predictor.league import effective_ownership, lineup_from_picks
from predictor.models import PointsModel
from predictor.recommend import ev_table, predict_upcoming
from predictor.simulate import Lineup, motw_odds, score_lineups, simulate_points


def run(entry: int, league_id: str = config.DEFAULT_LEAGUE_ID, mode: str = "balanced",
        client: FPLClient | None = None, season: str = config.CURRENT_SEASON, first_gw: int = 2,
        n_sims: int = 3000) -> pd.DataFrame:
    client = client or FPLClient(fixtures_dir=fpl_config.get_fixtures_dir())
    model = PointsModel.load()
    boot = client.bootstrap()
    fixtures = live.fixtures_frame(client.fixtures())
    players = live.players_frame(boot)
    positions = dict(zip(players["element"], players["position"], strict=False))
    finished = [e["id"] for e in boot["events"] if e.get("finished")]
    past = history.load_history()
    past = past[past["season"] != season]
    cur = live.current_history(client, boot, fixtures, season)

    _, managers = client.league_standings(league_id)
    ids = [int(m["entry"]) for m in managers]
    histories, _ = fetch_many(client.entry_history, ids)
    net = {e: {r["event"]: r["points"] - r.get("event_transfers_cost", 0) for r in h.get("current", [])}
           for e, h in histories.items()}

    rows = []
    for gw in [g for g in finished if g >= first_gw]:
        hist = pd.concat([past, cur[cur["gw"] < gw]], ignore_index=True)
        # Prices and availability are today's (history isn't public) — a known approximation.
        pred = predict_upcoming(model, hist, players.assign(chance=float("nan"), status="a"), fixtures, gw, 1, season)
        P, cols = ev_table(players.assign(chance=float("nan"), status="a"), pred, gw, 1)
        my = client.entry_picks(entry, gw)
        squad = [int(p["element"]) for p in my.get("picks", []) if int(p["element"]) in positions]
        if len(squad) < 15:
            continue
        pool = P[P["element"].isin(squad)].reset_index(drop=True)
        sell = dict(zip(pool["element"], pool["price"], strict=False))
        base = optimize.solve(pool, cols, squad=squad, sell_price=sell, bank=0, free_transfers=0, max_transfers=0)
        chosen = base
        if mode != "season":
            rival_picks, _ = fetch_many(lambda e, g=gw: client.entry_picks(e, g - 1), [e for e in ids if e != entry])
            rivals = [lu for p in rival_picks.values() if (lu := lineup_from_picks("r", p, positions))]
            eo, eo_cap = effective_ownership(rivals)
            cands = [base] + [optimize.tilted(pool, cols, base, eo, eo_cap, lam, squad=squad, sell_price=sell,
                                              bank=0, free_transfers=0) for lam in config.EO_TILTS]
            lus = [Lineup(str(i), c.xi, c.bench, c.captain, c.vice) for i, c in enumerate(cands)]
            els = sorted({p for lu in lus + rivals for p in lu.xi + lu.bench})
            pts, played = simulate_points(pred, model.residuals, els, n_sims=n_sims)
            odds = motw_odds(score_lineups(lus + rivals, els, positions, pts, played), len(lus))
            odds["ev"] = [c.ev for c in cands]
            ok = odds[odds["ev"] >= base.ev - config.BALANCED_EV_WINDOW] if mode == "balanced" else odds
            chosen = cands[int(ok["p_win"].idxmax())]
        live_pts = client.event_live(gw)
        pts = {int(e["id"]): e["stats"]["total_points"] for e in live_pts.get("elements", [])}
        mins = {int(e["id"]): e["stats"]["minutes"] for e in live_pts.get("elements", [])}
        hits = int((my.get("entry_history") or {}).get("event_transfers_cost", 0))
        engine = score_actual(chosen.xi, chosen.bench, chosen.captain, chosen.vice, pts, mins, positions) - hits
        league_week = {e: n.get(gw) for e, n in net.items() if n.get(gw) is not None}
        others = [v for e, v in league_week.items() if e != entry]
        actual = league_week.get(entry)
        best_other = max(others) if others else 0
        rows.append({
            "gw": gw, "your_score": actual, "engine_score": engine, "league_best_other": best_other,
            "you_won": actual is not None and actual >= best_other,
            "engine_would_win": engine >= best_other,
            "engine_rank": 1 + sum(v > engine for v in others),
            "your_rank": 1 + sum(v > (actual or 0) for v in others),
        })
    return pd.DataFrame(rows)
