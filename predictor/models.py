"""Two-stage points model.

Stage A — minutes: P(0), P(1-59), P(60+)        (LightGBM multiclass)
Stage B — points given minutes band: E[pts | band] (LightGBM regression, band is a feature)
Expected points = P(1-59)·E[pts | 1-59] + P(60+)·E[pts | 60+]

Out-of-fold residuals (actual − E[pts | band]) by position and band are stored with the model,
so the simulator can draw a realistic spread of scores rather than just the mean.
"""

from __future__ import annotations

import json
import pickle
from dataclasses import dataclass, field
from datetime import UTC, datetime

import lightgbm as lgb
import numpy as np
import pandas as pd

from predictor import config
from predictor.features import feature_columns

MINUTES_PARAMS = dict(objective="multiclass", num_class=3, n_estimators=400, learning_rate=0.04,
                      num_leaves=31, min_child_samples=50, subsample=0.8, subsample_freq=1,
                      colsample_bytree=0.8, reg_lambda=1.0, verbose=-1)
POINTS_PARAMS = dict(objective="regression", n_estimators=500, learning_rate=0.03, num_leaves=31,
                     min_child_samples=80, subsample=0.8, subsample_freq=1, colsample_bytree=0.8,
                     reg_lambda=2.0, verbose=-1)
RESIDUAL_SAMPLE = 4000


@dataclass
class PointsModel:
    features: list[str]
    minutes: lgb.LGBMClassifier
    points: lgb.LGBMRegressor
    residuals: dict[str, np.ndarray] = field(default_factory=dict)  # "MID|2" -> array
    meta: dict = field(default_factory=dict)

    # ---------------------------------------------------------------- fit / predict
    @classmethod
    def fit(cls, train: pd.DataFrame, seed: int = config.SEED) -> PointsModel:
        feats = feature_columns(train)
        X = train[feats]
        mins = lgb.LGBMClassifier(**MINUTES_PARAMS, random_state=seed).fit(X, train["band"])
        played = train[train["band"] > 0]
        Xp = played[feats].assign(band=played["band"])
        pts = lgb.LGBMRegressor(**POINTS_PARAMS, random_state=seed).fit(Xp, played["total_points"])
        meta = {"trained_at": datetime.now(UTC).isoformat(timespec="seconds"), "rows": len(train),
                "seasons": sorted(train["season"].unique().tolist())}
        return cls(feats, mins, pts, meta=meta)

    def predict(self, rows: pd.DataFrame) -> pd.DataFrame:
        """Per-fixture probabilities and expected points (columns p0, p1, p2, e1, e2, ev)."""
        X = rows[self.features]
        probs = self.minutes.predict_proba(X)
        out = pd.DataFrame(probs, columns=["p0", "p1", "p2"], index=rows.index)
        for band in (1, 2):
            out[f"e{band}"] = self.points.predict(X.assign(band=band))
        out["e1"] = out["e1"].clip(lower=0)
        out["e2"] = out["e2"].clip(lower=0)
        out["ev"] = out["p1"] * out["e1"] + out["p2"] * out["e2"]
        return out

    # ---------------------------------------------------------------- residuals
    def set_residuals(self, scored: pd.DataFrame, seed: int = config.SEED) -> None:
        """Store out-of-fold residuals from backtest rows (needs position, band, total_points, e1, e2)."""
        rng = np.random.default_rng(seed)
        played = scored[scored["band"] > 0]
        pred = np.where(played["band"] == 2, played["e2"], played["e1"])
        res = played["total_points"].to_numpy() - pred
        self.residuals = {}
        for pos in config.POSITIONS:
            for band in (1, 2):
                mask = ((played["position"] == pos) & (played["band"] == band)).to_numpy()
                r = res[mask]
                if len(r) > RESIDUAL_SAMPLE:
                    r = rng.choice(r, RESIDUAL_SAMPLE, replace=False)
                self.residuals[f"{pos}|{band}"] = np.sort(r)

    # ---------------------------------------------------------------- persistence
    def save(self, folder=config.MODELS_DIR) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "points_model.pkl", "wb") as fh:
            pickle.dump(self, fh)
        (folder / "points_model.json").write_text(json.dumps(self.meta, indent=2, default=str))

    @staticmethod
    def load(folder=config.MODELS_DIR) -> PointsModel:
        path = folder / "points_model.pkl"
        if not path.exists():
            raise FileNotFoundError("No trained model yet. Run: python -m predictor train")
        with open(path, "rb") as fh:
            return pickle.load(fh)  # noqa: S301 - our own file


def gw_expected_points(rows: pd.DataFrame, pred: pd.DataFrame) -> pd.DataFrame:
    """Sum fixture predictions to one row per (element, gw). Double GWs add up; blanks are absent."""
    df = rows[["element", "gw"]].join(pred)
    return (df.groupby(["element", "gw"])
            .agg(ev=("ev", "sum"), p_play=("p0", lambda p: 1 - np.prod(p)), n_fix=("ev", "size"))
            .reset_index())
