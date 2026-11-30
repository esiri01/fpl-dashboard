"""Historical gameweek data from github.com/vaastav/Fantasy-Premier-League.

One row per (player, fixture) in a common schema shared with the live data, so the
same feature code runs on both.
"""

from __future__ import annotations

import logging
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from predictor import config

log = logging.getLogger(__name__)

FILES = {"merged_gw.csv": "gws/merged_gw.csv", "players_raw.csv": "players_raw.csv",
         "fixtures.csv": "fixtures.csv", "teams.csv": "teams.csv"}

# Common schema: name in our frame -> source column(s)
NUMERIC = {
    "minutes": "minutes",
    "total_points": "total_points",
    "goals_scored": "goals_scored",
    "assists": "assists",
    "xg": "expected_goals",
    "xa": "expected_assists",
    "xgi": "expected_goal_involvements",
    "xgc": "expected_goals_conceded",
    "bps": "bps",
    "bonus": "bonus",
    "ict": "ict_index",
    "clean_sheets": "clean_sheets",
    "goals_conceded": "goals_conceded",
    "saves": "saves",
    "dc": "defensive_contribution",
    "starts": "starts",
    "value": "value",
    "selected": "selected",
    "xp": "xP",
}

COLUMNS = ["season", "gw", "element", "name", "position", "team_id", "opp_id", "was_home",
           "fixture", "kickoff_time", "team_goals", "opp_goals", *NUMERIC]


def download_season(season: str, dest: Path = config.RAW_DIR, force: bool = False) -> Path:
    """Download one season's CSVs (skips files already on disk)."""
    folder = dest / season
    folder.mkdir(parents=True, exist_ok=True)
    for local, remote in FILES.items():
        target = folder / local
        if target.exists() and not force:
            continue
        url = f"{config.VAASTAV_BASE}/{season}/{remote}"
        resp = requests.get(url, timeout=120)
        resp.raise_for_status()
        target.write_bytes(resp.content)
        log.info("Downloaded %s", url)
    return folder


def normalise(merged: pd.DataFrame, teams: pd.DataFrame, season: str) -> pd.DataFrame:
    """vaastav ``merged_gw.csv`` -> common schema."""
    df = merged.copy()
    df = df[df["position"].isin(config.POSITIONS)]  # drops assistant-manager rows ("AM")
    name_to_id = dict(zip(teams["name"], teams["id"], strict=False))
    if pd.api.types.is_numeric_dtype(df["team"]):
        df["team_id"] = df["team"].astype(int)
    else:
        df["team_id"] = df["team"].map(name_to_id)
    out = pd.DataFrame({
        "season": season,
        "gw": df["GW"].astype(int) if "GW" in df else df["round"].astype(int),
        "element": df["element"].astype(int),
        "name": df["name"].astype(str),
        "position": df["position"],
        "team_id": df["team_id"],
        "opp_id": df["opponent_team"].astype(int),
        "was_home": df["was_home"].astype(str).str.lower().isin(["true", "1"]),
        "fixture": df["fixture"].astype(int),
        "kickoff_time": pd.to_datetime(df["kickoff_time"], utc=True, errors="coerce"),
    })
    h = pd.to_numeric(df["team_h_score"], errors="coerce")
    a = pd.to_numeric(df["team_a_score"], errors="coerce")
    out["team_goals"] = np.where(out["was_home"], h, a)
    out["opp_goals"] = np.where(out["was_home"], a, h)
    for col, src in NUMERIC.items():
        out[col] = pd.to_numeric(df[src], errors="coerce") if src in df else np.nan
    out = out.dropna(subset=["team_id"])
    out["team_id"] = out["team_id"].astype(int)
    return out[COLUMNS].reset_index(drop=True)


def load_season(season: str, raw: Path = config.RAW_DIR) -> pd.DataFrame:
    folder = raw / season
    merged = pd.read_csv(folder / "merged_gw.csv", low_memory=False, encoding="utf-8",
                         encoding_errors="replace")
    teams = pd.read_csv(folder / "teams.csv")
    return normalise(merged, teams, season)


def build_history(seasons: list[str], download: bool = True) -> pd.DataFrame:
    """All requested seasons in the common schema, cached as Parquet."""
    frames = []
    for s in seasons:
        if download:
            download_season(s)
        frames.append(load_season(s))
    hist = pd.concat(frames, ignore_index=True)
    hist.to_parquet(config.PROCESSED_DIR / "history.parquet", index=False)
    return hist


def load_history() -> pd.DataFrame:
    path = config.PROCESSED_DIR / "history.parquet"
    if not path.exists():
        raise FileNotFoundError("No processed history yet. Run: python -m predictor update-data")
    return pd.read_parquet(path)
