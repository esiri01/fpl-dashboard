"""Synthetic data for predictor tests (no network, no real players)."""

import numpy as np
import pandas as pd

from predictor.data.history import COLUMNS


def synthetic_history(seed: int = 0, seasons=("2024-25", "2025-26"), n_gw: int = 8) -> pd.DataFrame:
    """Small fake history: 4 teams x 6 players. Team 1 has a double GW5, team 3 blanks GW5."""
    rng = np.random.default_rng(seed)
    positions = ["GK", "DEF", "DEF", "MID", "MID", "FWD"]
    rows = []
    fixture_id = 0
    for season in seasons:
        for gw in range(1, n_gw + 1):
            pairs = [(1, 2), (3, 4)]
            if gw == 5:
                pairs = [(1, 2), (4, 1)]  # team 1 plays twice, team 3 blanks
            for i, (h, a) in enumerate(pairs):
                fixture_id += 1
                hg, ag = rng.integers(0, 4, 2)
                kick = pd.Timestamp("2025-01-01T12:00Z") + pd.Timedelta(days=7 * gw + i)
                for team, opp, home, gf, ga in ((h, a, True, hg, ag), (a, h, False, ag, hg)):
                    for j, pos in enumerate(positions):
                        element = team * 10 + j
                        minutes = int(rng.choice([0, 30, 90], p=[0.2, 0.2, 0.6]))
                        xg = float(rng.random() * 0.5) if pos != "GK" else 0.0
                        rows.append({
                            "season": season, "gw": gw, "element": element, "name": f"P{element}",
                            "position": pos, "team_id": team, "opp_id": opp, "was_home": home,
                            "fixture": fixture_id, "kickoff_time": kick, "team_goals": gf, "opp_goals": ga,
                            "minutes": minutes, "total_points": int(rng.integers(0, 10)) if minutes else 0,
                            "goals_scored": 0, "assists": 0, "xg": xg, "xa": xg / 2, "xgi": xg * 1.5,
                            "xgc": float(ga), "bps": int(rng.integers(0, 30)), "bonus": 0, "ict": 3.0,
                            "clean_sheets": int(ga == 0), "goals_conceded": ga, "saves": 0,
                            "dc": float(rng.integers(0, 12)), "starts": int(minutes >= 60),
                            "value": 50 + j, "selected": 1000, "xp": 2.0,
                        })
    return pd.DataFrame(rows)[COLUMNS]


def synthetic_players(n_per_pos: int = 12, seed: int = 1) -> pd.DataFrame:
    """Players across 10 clubs with prices and expected points."""
    rng = np.random.default_rng(seed)
    rows = []
    pid = 0
    for pos, base in (("GK", 45), ("DEF", 45), ("MID", 60), ("FWD", 65)):
        for _ in range(n_per_pos):
            pid += 1
            price = int(base + rng.integers(0, 50))
            rows.append({"element": pid, "position": pos, "team_id": int(pid % 10) + 1, "price": price,
                         "ev0": round(float(price / 15 + rng.random() * 2), 2),
                         "ev1": round(float(price / 15 + rng.random() * 2), 2), "can_start": True})
    return pd.DataFrame(rows)
