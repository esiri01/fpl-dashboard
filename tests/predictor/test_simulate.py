import numpy as np
import pandas as pd

from predictor import simulate
from predictor.league import effective_ownership, lineup_from_picks
from predictor.simulate import Lineup

POS = (["GK"] * 2 + ["DEF"] * 5 + ["MID"] * 5 + ["FWD"] * 3)
RESID = {f"{p}|{b}": np.array([-1.0, 0.0, 1.0]) for p in ("GK", "DEF", "MID", "FWD") for b in (1, 2)}


def squad_dist(p0=0.0, e2=4.0) -> pd.DataFrame:
    rows = []
    for i, pos in enumerate(POS, start=1):
        rows.append({"element": i, "fixture": 1 if i % 2 else 2, "team_id": 1 if i % 2 else 2,
                     "position": pos, "p0": p0, "p1": 0.0, "p2": 1 - p0, "e1": 1.0, "e2": e2})
    return pd.DataFrame(rows)


def my_lineup(**kw) -> Lineup:
    # XI: GK1, DEF 3-6 (4), MID 8-11 (4), FWD 13-14 (2) -> 4-4-2; bench GK2, DEF7, MID12, FWD15
    xi = [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14]
    return Lineup(name="me", xi=xi, bench=[2, 7, 12, 15], captain=13, vice=14, **kw)


POSITIONS = {i: p for i, p in enumerate(POS, start=1)}
ELEMENTS = list(range(1, 16))


def run(dist, lineups, n=2000, seed=1):
    pts, played = simulate.simulate_points(dist, RESID, ELEMENTS, n_sims=n, seed=seed)
    return simulate.score_lineups(lineups, ELEMENTS, POSITIONS, pts, played), pts, played


def test_reproducible_with_seed():
    a, _, _ = run(squad_dist(p0=0.3), [my_lineup()])
    b, _, _ = run(squad_dist(p0=0.3), [my_lineup()])
    assert np.array_equal(a, b)


def test_identical_teams_never_win_outright():
    scores, _, _ = run(squad_dist(p0=0.3), [my_lineup(), my_lineup()])
    odds = simulate.motw_odds(scores, 1)
    assert odds.at[0, "p_win_outright"] == 0
    assert odds.at[0, "p_win"] == 1


def test_player_who_does_not_play_scores_zero():
    d = squad_dist()
    d.loc[d["element"] == 5, ["p0", "p2"]] = [1.0, 0.0]
    pts, played = simulate.simulate_points(d, RESID, ELEMENTS, n_sims=500)
    assert (pts[:, 4] == 0).all() and not played[:, 4].any()


def test_auto_sub_brings_on_bench_player():
    d = squad_dist()
    d.loc[d["element"] == 5, ["p0", "p2"]] = [1.0, 0.0]  # a starting DEF doesn't play
    scores, pts, _ = run(d, [my_lineup()])
    expected = pts[:, [p - 1 for p in my_lineup().xi if p != 5]].sum(axis=1) + pts[:, 6] + pts[:, 12]
    assert np.allclose(scores[:, 0], expected)  # DEF7 (first outfield sub) came on; captain FWD13 x2


def test_formation_blocks_illegal_sub():
    # 3-5-2 with a DEF missing: only a DEF can replace him (DEF would drop to 2)
    xi = [1, 3, 4, 5, 8, 9, 10, 11, 12, 13, 14]
    lu = Lineup("me", xi, [2, 15, 7, 6], captain=13, vice=14)
    d = squad_dist()
    d.loc[d["element"] == 5, ["p0", "p2"]] = [1.0, 0.0]
    scores, pts, _ = run(d, [lu])
    expected = pts[:, [p - 1 for p in xi if p != 5]].sum(axis=1) + pts[:, 6] + pts[:, 12]
    assert np.allclose(scores[:, 0], expected)  # FWD15 skipped, DEF7 came on


def test_vice_captain_covers_and_triple_captain():
    d = squad_dist()
    d.loc[d["element"] == 13, ["p0", "p2"]] = [1.0, 0.0]
    scores, pts, _ = run(d, [my_lineup(), my_lineup(cap_mult=3)])
    vice = pts[:, 13]
    assert np.allclose(scores[:, 1] - scores[:, 0], vice)


def test_hits_are_subtracted():
    a, _, _ = run(squad_dist(), [my_lineup(), my_lineup(hits=2)])
    assert np.allclose(a[:, 0] - a[:, 1], 8)


def test_effective_ownership():
    lus = [Lineup(str(i), [1, 2, 3], [], captain=1 if i < 3 else 2, vice=3) for i in range(4)]
    eo, cap = effective_ownership(lus)
    assert eo[1] == 1.0 and cap[1] == 0.75 and cap[2] == 0.25


def test_lineup_from_picks_puts_gk_first_on_bench():
    picks = {"picks": [{"element": i, "position": i, "is_captain": i == 13, "is_vice_captain": i == 14}
                       for i in [1, 3, 4, 5, 6, 8, 9, 10, 11, 13, 14, 7, 2, 12, 15]]}
    # renumber positions to the order given
    for n, p in enumerate(picks["picks"], start=1):
        p["position"] = n
    lu = lineup_from_picks("r", picks, POSITIONS)
    assert lu.bench[0] == 2 and lu.captain == 13 and len(lu.xi) == 11
