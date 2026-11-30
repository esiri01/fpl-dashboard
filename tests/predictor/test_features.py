import numpy as np
import pandas as pd
import pytest
from synth import synthetic_history

from predictor import features
from predictor.models import gw_expected_points


@pytest.fixture
def hist():
    return synthetic_history()


def _feature_block(tf: pd.DataFrame, upto: int) -> pd.DataFrame:
    cols = features.feature_columns(tf)
    sub = tf[(tf["season"] == "2025-26") & (tf["gw"] <= upto)]
    return sub.sort_values(["element", "fixture"])[["element", "fixture", *cols]].reset_index(drop=True)


def test_no_leakage_from_future_gameweeks(hist):
    """Features for GW t must not change when data from GW >= t changes."""
    t = 5
    base = features.training_frame(hist)
    changed = hist.copy()
    future = (changed["season"] == "2025-26") & (changed["gw"] >= t)
    changed.loc[future, "total_points"] = changed.loc[future, "total_points"] * 10 + 7
    changed.loc[future, "minutes"] = 90
    changed.loc[future, "xg"] = 3.0
    changed.loc[future, "team_goals"] = 9
    after = features.training_frame(changed)
    a, b = _feature_block(base, t), _feature_block(after, t)
    pd.testing.assert_frame_equal(a, b, check_exact=False)


def test_double_gameweek_rows_and_shared_features(hist):
    tf = features.training_frame(hist)
    dgw = tf[(tf["season"] == "2025-26") & (tf["gw"] == 5) & (tf["team_id"] == 1)]
    assert dgw.groupby("element").size().eq(2).all()
    assert dgw["n_fix_gw"].eq(2).all()
    # the second match of a double GW can't see the first match's result
    one = dgw[dgw["element"] == 13].sort_values("fixture")
    assert np.isclose(one["pts_pf_3"].iloc[0], one["pts_pf_3"].iloc[1], equal_nan=True)


def test_blank_gameweek_has_no_rows(hist):
    tf = features.training_frame(hist)
    assert tf[(tf["season"] == "2025-26") & (tf["gw"] == 5) & (tf["team_id"] == 3)].empty


def test_expected_points_add_up_over_a_double_gameweek():
    rows = pd.DataFrame({"element": [1, 1, 2], "gw": [5, 5, 5]})
    pred = pd.DataFrame({"ev": [3.0, 2.5, 4.0], "p0": [0.2, 0.5, 0.1]})
    out = gw_expected_points(rows, pred).set_index("element")
    assert out.at[1, "ev"] == 5.5
    assert out.at[1, "n_fix"] == 2
    assert np.isclose(out.at[1, "p_play"], 1 - 0.2 * 0.5)


def test_missing_stats_stay_unknown(hist):
    h = hist.copy()
    h.loc[h["season"] == "2024-25", "dc"] = np.nan  # season that didn't record it
    tf = features.training_frame(h)
    later = tf[(tf["season"] == "2024-25") & (tf["gw"] > 2)]
    assert later["dc_p90_5"].isna().all()


def test_minutes_band():
    assert features.minutes_band(pd.Series([0, 1, 59, 60, 90])).tolist() == [0, 1, 1, 2, 2]


def test_prediction_frame_uses_latest_state(hist):
    players = pd.DataFrame({"element": [13], "name": ["P13"], "position": ["MID"], "team_id": [1], "price": [55]})
    upcoming = pd.DataFrame({"team_id": [1, 1], "opp_id": [2, 3], "was_home": [True, False],
                             "event": [9, 10], "fixture": [901, 902]})
    rows = features.prediction_frame(hist, upcoming, players, "2025-26")
    assert len(rows) == 2
    state = features.player_state(hist)
    last = state[(state["season"] == "2025-26") & (state["element"] == 13)].iloc[-1]
    assert np.allclose(rows["pts_pf_5"], last["pts_pf_5"])
