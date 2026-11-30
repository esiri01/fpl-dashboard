"""Settings for the weekly team predictor."""

from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "data"
RAW_DIR = DATA_DIR / "raw"
PROCESSED_DIR = DATA_DIR / "processed"
CACHE_DIR = DATA_DIR / "cache"
MODELS_DIR = ROOT / "models"
REPORTS_DIR = ROOT / "reports"
RECOMMENDATIONS_DIR = ROOT / "recommendations"
PREDICTIONS_DIR = ROOT / "predictions"

# Historical data: github.com/vaastav/Fantasy-Premier-League
VAASTAV_BASE = "https://raw.githubusercontent.com/vaastav/Fantasy-Premier-League/master/data"
TRAIN_SEASONS = ["2021-22", "2022-23", "2023-24", "2024-25", "2025-26"]
CURRENT_SEASON = os.environ.get("FPL_SEASON", "2026-27")

DEFAULT_LEAGUE_ID = os.environ.get("FPL_LEAGUE_ID", "799250")  # Mech Peeps
DEFAULT_ENTRY_ID = os.environ.get("FPL_ENTRY_ID")  # your FPL team ID

# Rolling windows (in gameweeks the player's team actually played)
WINDOWS = (3, 5, 10)
TEAM_WINDOW = 6

# Optimizer
HORIZON = 3
DISCOUNT = 0.85
BENCH_WEIGHT = 0.1
VICE_WEIGHT = 0.05
HIT_COST = 4
MAX_FREE_TRANSFERS = 5
BUDGET_TENTHS = 1000  # £100.0m, prices are in tenths
SQUAD_QUOTA = {"GK": 2, "DEF": 5, "MID": 5, "FWD": 3}
XI_MIN = {"GK": 1, "DEF": 3, "MID": 2, "FWD": 1}
XI_MAX = {"GK": 1, "DEF": 5, "MID": 5, "FWD": 3}
MAX_PER_CLUB = 3
UNAVAILABLE_BELOW = 25  # chance_of_playing (%) at or below this can't start in the next GW

# Manager of the Week layer
N_SIMS = 10_000
SEED = 42
TEAM_CORRELATION = 0.35  # shared "team had a good day" factor in the simulation
EO_TILTS = (0.25, 0.5, 0.75)  # differential tilts used to generate MotW candidate lineups
TOP_K = 6  # max-EV alternatives (differ by at least one XI player or the captain)
BALANCED_EV_WINDOW = 2.0  # balanced mode: best P(win) within this many EV points of the best

# Chip suggestion thresholds (expected-point gain over not playing the chip)
CHIP_THRESHOLDS = {"bboost": 12.0, "3xc": 9.0, "freehit": 12.0, "wildcard": 15.0}

POSITIONS = ["GK", "DEF", "MID", "FWD"]
ELEMENT_TYPE_TO_POS = {1: "GK", 2: "DEF", 3: "MID", 4: "FWD"}

for _d in (RAW_DIR, PROCESSED_DIR, CACHE_DIR, MODELS_DIR):
    _d.mkdir(parents=True, exist_ok=True)
