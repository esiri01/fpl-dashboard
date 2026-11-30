import pandas as pd
import pytest
from synth import synthetic_players

from predictor import config, optimize


@pytest.fixture
def players():
    return synthetic_players()


def check_valid(sol: optimize.Solution, players: pd.DataFrame, budget: int | None = None) -> None:
    info = players.set_index("element")
    assert len(sol.squad) == 15 and len(set(sol.squad)) == 15
    assert len(sol.xi) == 11 and set(sol.xi) <= set(sol.squad)
    assert sorted(sol.bench) == sorted(set(sol.squad) - set(sol.xi))
    squad_pos = info.loc[sol.squad, "position"].value_counts()
    for pos, n in config.SQUAD_QUOTA.items():
        assert squad_pos.get(pos, 0) == n
    xi_pos = info.loc[sol.xi, "position"].value_counts()
    for pos in config.POSITIONS:
        assert config.XI_MIN[pos] <= xi_pos.get(pos, 0) <= config.XI_MAX[pos]
    assert info.loc[sol.squad, "team_id"].value_counts().max() <= config.MAX_PER_CLUB
    assert sol.captain in sol.xi and sol.vice in sol.xi and sol.captain != sol.vice
    assert info.at[sol.bench[0], "position"] == "GK"
    if budget is not None:
        assert info.loc[sol.squad, "price"].sum() <= budget


def test_fresh_squad_follows_every_rule(players):
    sol = optimize.solve(players, ["ev0"], squad=None, bank=1000)
    check_valid(sol, players, budget=1000)
    assert sol.hits == 0
    xi_ev = players.set_index("element").loc[sol.xi, "ev0"]
    assert sol.captain == xi_ev.idxmax()


def test_hits_counted_when_transfers_exceed_free_transfers(players):
    base = optimize.solve(players, ["ev0"], squad=None, bank=1000)
    p = players.copy()
    outside = p[~p["element"].isin(base.squad) & p["position"].eq("MID")].nsmallest(2, "price")["element"]
    p.loc[p["element"].isin(outside), "ev0"] = 50.0  # two must-haves outside the squad
    sell = dict(zip(p["element"], p["price"], strict=False))
    sol = optimize.solve(p, ["ev0"], squad=base.squad, sell_price=sell, bank=base.bank_after + 300, free_transfers=1)
    check_valid(sol, p)
    assert set(outside) <= set(sol.buys)
    assert sol.hits == len(sol.buys) - 1


def test_max_hits_and_max_transfers(players):
    base = optimize.solve(players, ["ev0"], squad=None, bank=1000)
    p = players.copy()
    p.loc[~p["element"].isin(base.squad), "ev0"] += 5
    sell = dict(zip(p["element"], p["price"], strict=False))
    sol = optimize.solve(p, ["ev0"], squad=base.squad, sell_price=sell, bank=base.bank_after,
                         free_transfers=1, max_hits=0)
    assert sol.hits == 0 and len(sol.buys) <= 1
    roll = optimize.solve(p, ["ev0"], squad=base.squad, sell_price=sell, bank=base.bank_after,
                          free_transfers=1, max_transfers=0)
    assert roll.buys == [] and sorted(roll.squad) == sorted(base.squad)


def test_injured_player_cannot_start(players):
    base = optimize.solve(players, ["ev0"], squad=None, bank=1000)
    star = players.set_index("element").loc[base.xi, "ev0"].idxmax()
    p = players.copy()
    p.loc[p["element"] == star, "can_start"] = False
    sell = dict(zip(p["element"], p["price"], strict=False))
    sol = optimize.solve(p, ["ev0"], squad=base.squad, sell_price=sell, bank=base.bank_after,
                         free_transfers=1, max_transfers=0)
    assert star not in sol.xi


def test_budget_respected_with_selling_prices(players):
    base = optimize.solve(players, ["ev0"], squad=None, bank=1000)
    sell = {pid: 40 for pid in base.squad}  # big losses on resale
    sol = optimize.solve(players, ["ev0", "ev1"], squad=base.squad, sell_price=sell, bank=0, free_transfers=2)
    kept = [p for p in sol.squad if p in base.squad]
    bought = players.set_index("element").loc[[p for p in sol.squad if p not in base.squad], "price"].sum()
    assert bought <= 40 * (15 - len(kept))


def test_free_hit_reverts_next_week(players):
    base = optimize.solve(players, ["ev0"], squad=None, bank=1000)
    sell = dict(zip(players["element"], players["price"], strict=False))
    p = players.copy()
    p.loc[~p["element"].isin(base.squad), "ev0"] += 3  # next week favours a new team
    sol = optimize.solve(p, ["ev0", "ev1"], squad=base.squad, sell_price=sell, bank=base.bank_after,
                         free_transfers=1, chip="freehit", max_hits=0)
    assert sol.hits == 0 and len(sol.buys) > 1
    nxt = sol.plan[0]
    reverted = (set(base.squad) - set(nxt["sells"])) | set(nxt["buys"])
    assert reverted == set(nxt["squad"])
    # free transfers are kept through a Free Hit and still grow by one (1 -> 2)
    assert len(nxt["buys"]) <= 2 + nxt["hits"]


def test_top_k_solutions_differ(players):
    sols = optimize.top_k(players, ["ev0"], k=3, squad=None, bank=1000)
    keys = {(tuple(sorted(s.xi)), s.captain) for s in sols}
    assert len(keys) == 3
    assert sols[0].objective >= sols[1].objective >= sols[2].objective - 1e-6


def test_selling_price_rule():
    assert optimize.selling_price_rule(50, 53) == 51
    assert optimize.selling_price_rule(50, 52) == 51
    assert optimize.selling_price_rule(50, 51) == 50
    assert optimize.selling_price_rule(50, 48) == 48


def test_decay_availability():
    assert optimize.decay_availability(float("nan"), 0) == 1.0
    assert optimize.decay_availability(0.0, 0) == 0.0
    assert optimize.decay_availability(0.0, 1) == 0.5
    assert optimize.decay_availability(75.0, 0) == 0.75
