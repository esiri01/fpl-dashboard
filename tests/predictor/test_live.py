from predictor.data import live


def test_players_frame_skips_non_players():
    boot = {"elements": [
        {"id": 1, "element_type": 3, "team": 4, "now_cost": 75, "cost_change_start": 5, "web_name": "A",
         "first_name": "Al", "second_name": "A", "status": "d", "chance_of_playing_next_round": 75},
        {"id": 2, "element_type": 5, "team": 4, "now_cost": 15, "web_name": "Boss"},  # assistant manager
    ]}
    df = live.players_frame(boot)
    assert df["element"].tolist() == [1]
    row = df.iloc[0]
    assert row["position"] == "MID" and row["start_price"] == 70 and row["chance"] == 75


def test_free_transfers_bank_and_cap():
    history = {"current": [
        {"event": 1, "event_transfers": 0, "event_transfers_cost": 0},
        {"event": 2, "event_transfers": 0, "event_transfers_cost": 0},   # roll -> 2
        {"event": 3, "event_transfers": 3, "event_transfers_cost": 4},   # 2 free + 1 hit -> 1
        {"event": 4, "event_transfers": 0, "event_transfers_cost": 0},   # -> 2
    ], "chips": []}
    assert live.estimate_free_transfers(history, next_gw=3) == 2
    assert live.estimate_free_transfers(history, next_gw=4) == 1
    assert live.estimate_free_transfers(history, next_gw=5) == 2
    many = {"current": [{"event": g, "event_transfers": 0, "event_transfers_cost": 0} for g in range(1, 12)],
            "chips": []}
    assert live.estimate_free_transfers(many, next_gw=12) == 5


def test_chips_available_by_window():
    rules = [{"name": n, "start_event": a, "stop_event": b}
             for n in ("wildcard", "bboost") for a, b in ((1, 19), (20, 38))]
    history = {"chips": [{"name": "wildcard", "event": 5}]}
    assert live.chips_available(history, rules, 12) == ["bboost"]
    assert live.chips_available(history, rules, 22) == ["bboost", "wildcard"]


def test_team_fixtures_both_sides():
    fx = live.fixtures_frame([{"id": 9, "event": 3, "team_h": 1, "team_a": 2, "team_h_difficulty": 2,
                               "team_a_difficulty": 4, "kickoff_time": "2026-09-01T14:00:00Z", "finished": False}])
    tf = live.team_fixtures(fx).set_index("team_id")
    assert bool(tf.at[1, "was_home"]) and not bool(tf.at[2, "was_home"])
    assert tf.at[1, "opp_id"] == 2 and tf.at[2, "fdr"] == 4
