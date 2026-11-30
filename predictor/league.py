"""Mini-league view: rivals' lineups and effective ownership (EO)."""

from __future__ import annotations

from collections import Counter

from predictor.simulate import Lineup


def lineup_from_picks(name: str, picks: dict, positions: dict[int, str]) -> Lineup | None:
    """Turn an /entry/{id}/event/{gw}/picks/ payload into a Lineup for next week.

    Last week's chip is ignored (assume a normal week, captain x2). Players who have left the
    game (not in ``positions``) are dropped; the lineup is skipped if that breaks it.
    """
    ps = sorted(picks.get("picks", []), key=lambda p: p.get("position", 0))
    ps = [p for p in ps if int(p["element"]) in positions]
    if len(ps) < 15:
        return None
    xi = [int(p["element"]) for p in ps[:11]]
    bench = [int(p["element"]) for p in ps[11:15]]
    bench = sorted(bench, key=lambda e: positions[e] != "GK")  # GK first
    cap = next((int(p["element"]) for p in ps if p.get("is_captain")), xi[0])
    vice = next((int(p["element"]) for p in ps if p.get("is_vice_captain")), xi[1])
    return Lineup(name=name, xi=xi, bench=bench, captain=cap, vice=vice)


def effective_ownership(lineups: list[Lineup]) -> tuple[dict[int, float], dict[int, float]]:
    """Share of rivals starting each player, and share captaining each player."""
    n = max(len(lineups), 1)
    start = Counter(p for lu in lineups for p in lu.xi)
    cap = Counter(lu.captain for lu in lineups)
    return {p: c / n for p, c in start.items()}, {p: c / n for p, c in cap.items()}
