"""Live data from the public FPL API, reshaped for the predictor.

Wraps ``fpl.api.FPLClient`` (retries, timeouts, User-Agent, offline fixtures).
"""

from __future__ import annotations

import datetime as dt
import logging
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from fpl.api import FPLClient, NotFound, fetch_many
from predictor import config
from predictor.data.history import normalise
from predictor.optimize import selling_price_rule

log = logging.getLogger(__name__)


# ------------------------------------------------------------------ players & fixtures
def players_frame(boot: dict) -> pd.DataFrame:
    """Every player in the game with price, availability and team."""
    rows = []
    for p in boot.get("elements", []):
        pos = config.ELEMENT_TYPE_TO_POS.get(p.get("element_type"))
        if pos is None:  # assistant managers etc.
            continue
        chance = p.get("chance_of_playing_next_round")
        rows.append({
            "element": p["id"],
            "web_name": p.get("web_name", str(p["id"])),
            "name": f"{p.get('first_name', '')} {p.get('second_name', '')}".strip(),
            "position": pos,
            "team_id": p.get("team"),
            "price": int(p.get("now_cost", 0)),
            "start_price": int(p.get("now_cost", 0)) - int(p.get("cost_change_start", 0) or 0),
            "status": p.get("status", "a"),
            "chance": float(chance) if chance is not None else np.nan,
            "news": p.get("news", ""),
            "selected_by": float(p.get("selected_by_percent") or 0),
            "ep_next": float(p.get("ep_next") or 0),
        })
    return pd.DataFrame(rows)


def teams_frame(boot: dict) -> pd.DataFrame:
    return pd.DataFrame([{"id": t["id"], "name": t["name"], "short_name": t.get("short_name", "")}
                         for t in boot.get("teams", [])])


def fixtures_frame(fixtures: list[dict]) -> pd.DataFrame:
    """One row per fixture. ``event`` is NaN for postponed fixtures not yet rescheduled."""
    df = pd.DataFrame([{
        "fixture": f["id"],
        "event": f.get("event"),
        "team_h": f["team_h"],
        "team_a": f["team_a"],
        "team_h_difficulty": f.get("team_h_difficulty"),
        "team_a_difficulty": f.get("team_a_difficulty"),
        "kickoff_time": f.get("kickoff_time"),
        "finished": bool(f.get("finished")),
    } for f in fixtures])
    if not df.empty:
        df["kickoff_time"] = pd.to_datetime(df["kickoff_time"], utc=True, errors="coerce")
    return df


def team_fixtures(fixtures: pd.DataFrame) -> pd.DataFrame:
    """Fixtures from each team's point of view: team_id, opp_id, was_home, event, fdr."""
    home = fixtures.rename(columns={"team_h": "team_id", "team_a": "opp_id",
                                    "team_h_difficulty": "fdr"}).assign(was_home=True)
    away = fixtures.rename(columns={"team_a": "team_id", "team_h": "opp_id",
                                    "team_a_difficulty": "fdr"}).assign(was_home=False)
    cols = ["fixture", "event", "team_id", "opp_id", "was_home", "fdr", "kickoff_time", "finished"]
    return pd.concat([home[cols], away[cols]], ignore_index=True)


def next_gameweek(boot: dict) -> dict:
    """The next gameweek whose deadline hasn't passed."""
    now = dt.datetime.now(dt.UTC)
    for ev in boot.get("events", []):
        deadline = pd.Timestamp(ev["deadline_time"]).to_pydatetime()
        if ev.get("is_next") or deadline > now:
            return ev
    raise ValueError("No upcoming gameweek — the season is over.")


# ------------------------------------------------------------------ current-season history
def current_history(client: FPLClient, boot: dict, fixtures: pd.DataFrame,
                    season: str = config.CURRENT_SEASON, use_cache: bool = True) -> pd.DataFrame:
    """This season's per-fixture history for every player (one API call each, cached daily)."""
    cache = config.CACHE_DIR / f"current_history_{dt.date.today():%Y%m%d}.parquet"
    use_cache = use_cache and client.fixtures_dir is None  # never cache offline/demo data
    if use_cache and cache.exists():
        return pd.read_parquet(cache)

    players = players_frame(boot)
    results, failures = fetch_many(lambda pid: client.element_summary(pid), players["element"].tolist())
    if failures:
        log.warning("Couldn't load %d player histories", len(failures))
    rows = []
    for pid, data in results.items():
        rows.extend({**h, "element": pid} for h in data.get("history", []))
    if not rows:
        return pd.DataFrame()
    raw = pd.DataFrame(rows)
    info = players.set_index("element")
    fx = fixtures.set_index("fixture")
    raw["name"] = raw["element"].map(info["name"])
    raw["position"] = raw["element"].map(info["position"])
    home = raw["was_home"].astype(bool)
    raw["team"] = np.where(home, raw["fixture"].map(fx["team_h"]), raw["fixture"].map(fx["team_a"]))
    raw["GW"] = raw["round"]
    raw["xP"] = np.nan
    hist = normalise(raw, teams_frame(boot), season)
    if use_cache:
        hist.to_parquet(cache, index=False)
    return hist


# ------------------------------------------------------------------ my team
@dataclass
class MyTeam:
    entry: int
    squad: list[int]
    selling_price: dict[int, int]
    bank: int
    free_transfers: int
    chips_available: list[str]
    last_picks: dict = field(default_factory=dict)


def estimate_free_transfers(history: dict, next_gw: int) -> int:
    """Banked free transfers before ``next_gw``. Rules change; prefer the --free-transfers flag."""
    chips = {c["event"]: c["name"] for c in history.get("chips", [])}
    ft = 1
    for row in sorted(history.get("current", []), key=lambda r: r["event"]):
        gw = row["event"]
        if gw >= next_gw:
            break
        if gw == 1:
            ft = 1
            continue
        if chips.get(gw) in ("wildcard", "freehit"):
            ft = min(config.MAX_FREE_TRANSFERS, ft + 1)
            continue
        paid = row.get("event_transfers_cost", 0) // config.HIT_COST
        free_used = row.get("event_transfers", 0) - paid
        ft = min(config.MAX_FREE_TRANSFERS, max(ft - free_used, 0) + 1)
    return int(ft)


def chips_available(history: dict, chip_rules: list[dict], next_gw: int) -> list[str]:
    """Chips whose window includes ``next_gw`` and that haven't been used in that window."""
    used = [(c["name"], c["event"]) for c in history.get("chips", [])]
    if not chip_rules:  # older seasons: one of each
        return [c for c in ("wildcard", "freehit", "bboost", "3xc") if c not in {u[0] for u in used}]
    out = []
    for rule in chip_rules:
        name, start, stop = rule.get("name"), rule.get("start_event", 1), rule.get("stop_event", 38)
        if not (start <= next_gw <= stop):
            continue
        if any(n == name and start <= gw <= stop for n, gw in used):
            continue
        out.append(name)
    return sorted(set(out))


def load_my_team(client: FPLClient, entry: int, last_gw: int, next_gw: int, boot: dict) -> MyTeam:
    """Squad, bank, selling prices, free transfers and chips left for one manager."""
    picks = client.entry_picks(entry, last_gw)
    history = client.entry_history(entry)
    try:
        transfers = client.entry_transfers(entry)
    except NotFound:
        transfers = []
    players = players_frame(boot).set_index("element")
    squad = [int(p["element"]) for p in picks.get("picks", [])]
    if picks.get("active_chip") == "freehit":  # free hit reverts: use the squad from the GW before
        picks_before = client.entry_picks(entry, last_gw - 1)
        squad = [int(p["element"]) for p in picks_before.get("picks", [])]
    bought_at: dict[int, int] = {}
    for t in sorted(transfers, key=lambda t: t.get("time", "")):
        bought_at[int(t["element_in"])] = int(t["element_in_cost"])
    sell = {}
    for pid in squad:
        now = int(players.at[pid, "price"])
        buy = bought_at.get(pid, int(players.at[pid, "start_price"]))
        sell[pid] = selling_price_rule(buy, now)
    bank = int((picks.get("entry_history") or {}).get("bank", 0))
    return MyTeam(
        entry=entry,
        squad=squad,
        selling_price=sell,
        bank=bank,
        free_transfers=estimate_free_transfers(history, next_gw),
        chips_available=chips_available(history, boot.get("chips", []), next_gw),
        last_picks=picks,
    )


# ------------------------------------------------------------------ league rivals
def load_rivals(client: FPLClient, league_id: str, gw: int, exclude: int | None) -> dict[int, dict]:
    """Every other manager's picks for ``gw`` (their most recent team), keyed by entry."""
    _, managers = client.league_standings(league_id)
    names = {int(m["entry"]): m.get("player_name") or m.get("entry_name") for m in managers}
    ids = [e for e in names if e != exclude]
    picks, failures = fetch_many(lambda e: client.entry_picks(e, gw), ids)
    if failures:
        log.warning("Couldn't load picks for %d rivals", len(failures))
    for e, p in picks.items():
        p["manager"] = names[e]
    return picks
