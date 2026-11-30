"""Smoke tests: run the whole Streamlit script headlessly (no browser, no network)."""

from pathlib import Path

import pytest
import responses
from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]
APP = str(ROOT / "fpl_dashboard.py")


@pytest.fixture(autouse=True)
def fresh_caches():
    import streamlit as st

    st.cache_data.clear()
    st.cache_resource.clear()
    yield


def test_all_tabs_render_on_sample_data(monkeypatch):
    sample = ROOT / "sample_data"
    if not sample.exists():
        pytest.skip("run scripts/make_sample_data.py first")
    monkeypatch.setenv("FPL_FIXTURES_DIR", str(sample))
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]
    assert not at.error
    assert at.title[0].value == "Mech Peeps"
    assert len(at.tabs) == 4
    subheaders = [s.value for s in at.subheader]
    for expected in ("Gameweek 8 results", "Captaincy", "Points race", "Season stats",
                     "Points per gameweek", "Captain history", "Chips"):
        assert expected in subheaders


def _plan(league_id: str) -> dict:
    def p(i, pos):
        return {"id": i, "name": f"Player {i}", "position": pos, "team": "ABC", "price": 6.0, "ev": 4.2,
                "league_eo": 0.3}

    xi = [p(1, "GK")] + [p(i, "DEF") for i in range(2, 6)] + [p(i, "MID") for i in range(6, 10)] + [
        p(10, "FWD"), p(11, "FWD")]
    return {
        "gameweek": 9, "deadline": "2026-12-05T11:00:00Z", "generated_at": "2026-12-04T09:00:00+00:00",
        "entry": 1, "league_id": league_id, "mode": "balanced", "horizon": 3, "free_transfers": 1, "bank": 0.5,
        "rivals_simulated": 11,
        "transfers": {"out": [p(20, "MID")], "in": [{**p(6, "MID"), "reasons": ["Fixture: XYZ (H)"]}],
                      "hits": 0, "bank_after": 0.2},
        "starting_xi": xi, "bench": [p(12, "GK"), p(13, "DEF"), p(14, "MID"), p(15, "FWD")],
        "captain": {**xi[9], "reasons": ["Fixture: XYZ (H)"]}, "vice_captain": xi[10],
        "expected_points": 58.2, "p_win_motw": 0.14, "p_win_outright": 0.12, "p_top3": 0.38,
        "score_range_p10_p90": [44, 75],
        "captain_options": [{"name": "Player 10", "ev": 6.1, "league_cap_share": 0.4, "p_win": 0.14}],
        "alternatives": {k: {"label": k, "ev": 58.0, "p_win": 0.13, "p_top3": 0.35, "captain": "Player 10",
                             "transfers_in": ["Player 6"], "transfers_out": ["Player 20"], "hits": 0}
                         for k in ("safer", "balanced", "aggressive")},
        "chips": [{"chip": "Bench Boost", "code": "bboost", "ev_gain_over_horizon": 9.0, "ev_next_gw": 66.0,
                   "p_win": 0.3, "suggest": False}],
        "warnings": ["Player 3: 75% chance of playing"], "later_gameweeks": [], "notes": ["Test plan."],
    }


def test_next_gw_tab_shows_plan(monkeypatch, tmp_path):
    import json

    from fpl.views import next_gw

    sample = ROOT / "sample_data"
    if not sample.exists():
        pytest.skip("run scripts/make_sample_data.py first")
    monkeypatch.setenv("FPL_FIXTURES_DIR", str(sample))
    (tmp_path / "latest.json").write_text(json.dumps(_plan("799250")))
    monkeypatch.setattr(next_gw, "REC_DIR", tmp_path)
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception, [e.value for e in at.exception]
    subheaders = [s.value for s in at.subheader]
    for expected in ("Recommended XI", "Transfers", "Captain options", "Options"):
        assert expected in subheaders
    assert any("Chance of MotW" in m.label for m in at.metric)


@responses.activate
def test_api_down_shows_friendly_error(monkeypatch):
    monkeypatch.delenv("FPL_FIXTURES_DIR", raising=False)
    responses.get("https://fantasy.premierleague.com/api/bootstrap-static/", status=500)
    at = AppTest.from_file(APP, default_timeout=60).run()
    assert not at.exception
    assert at.error and "Couldn't load data" in at.error[0].value
