"""Printing and saving outputs (terminal table, JSON, CSV, Markdown backtest report)."""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

from predictor import config


def print_recommendation(r: dict) -> None:
    line = "─" * 64
    print(f"\n{line}\n  GAMEWEEK {r['gameweek']} PLAN  ·  mode: {r['mode']}  ·  deadline {r['deadline']}\n{line}")
    t = r["transfers"]
    if t["in"]:
        print(f"Transfers ({r['free_transfers']} free, {t['hits']} hit(s)):")
        for o, i in zip(t["out"], t["in"], strict=False):
            print(f"  OUT {o['name']:<16} £{o['price']:.1f}m  →  IN {i['name']:<16} £{i['price']:.1f}m")
            for why in i["reasons"]:
                print(f"        · {why}")
    else:
        print(f"Transfers: none — roll it ({r['free_transfers']} free transfer(s) available)")
    print(f"Bank after: £{t['bank_after']:.1f}m\n")
    print("Starting XI:")
    for p in r["starting_xi"]:
        tag = " (C)" if p["id"] == r["captain"]["id"] else " (VC)" if p["id"] == r["vice_captain"]["id"] else ""
        print(f"  {p['position']:<4}{p['name'] + tag:<22}{p['team']:<5} xP {p['ev']:>5.2f}   league EO {p['league_eo']:.0%}")
    print("Bench: " + ", ".join(f"{i + 1}. {p['name']}" for i, p in enumerate(r["bench"])))
    print(f"\nCaptain: {r['captain']['name']}")
    for why in r["captain"]["reasons"]:
        print(f"  · {why}")
    print(f"\nExpected points: {r['expected_points']}  (likely range {r['score_range_p10_p90'][0]}–{r['score_range_p10_p90'][1]})")
    print(f"P(win Manager of the Week): {r['p_win_motw']:.1%}   P(top 3): {r['p_top3']:.1%}"
          f"   vs {r['rivals_simulated']} rivals")
    print("\nCaptain options:")
    for c in r["captain_options"]:
        print(f"  {c['name']:<18} xP {c['ev']:>5.2f}   rivals captaining {c['league_cap_share']:.0%}   P(win) {c['p_win']:.1%}")
    print("\nAlternatives:")
    for k, a in r["alternatives"].items():
        tr = ", ".join(f"{o}→{i}" for o, i in zip(a["transfers_out"], a["transfers_in"], strict=False)) or "no transfers"
        print(f"  {k:<10} EV {a['ev']:>5.1f}  P(win) {a['p_win']:.1%}  C {a['captain']:<14} {tr}")
    if r["chips"]:
        print("\nChips:")
        for c in r["chips"]:
            flag = "  ← worth considering" if c["suggest"] else ""
            print(f"  {c['chip']:<15} +{c['ev_gain_over_horizon']:.1f} pts over horizon, P(win) {c['p_win']:.1%}{flag}")
    if r["warnings"]:
        print("\nWarnings:")
        for w in r["warnings"]:
            print(f"  ! {w}")
    print(line)


def save_recommendation(result: dict) -> tuple[Path, Path]:
    r = result["report"]
    config.RECOMMENDATIONS_DIR.mkdir(parents=True, exist_ok=True)
    config.PREDICTIONS_DIR.mkdir(parents=True, exist_ok=True)
    jpath = config.RECOMMENDATIONS_DIR / f"gw{r['gameweek']:02d}.json"
    jpath.write_text(json.dumps(r, indent=2, default=str))
    (config.RECOMMENDATIONS_DIR / "latest.json").write_text(json.dumps(r, indent=2, default=str))
    cpath = config.PREDICTIONS_DIR / f"gw{r['gameweek']:02d}.csv"
    cols = ["element", "name", "position", "gw", "fixture", "opp_id", "was_home", "p0", "p1", "p2", "e1", "e2", "ev"]
    result["predictions"][cols].round(3).to_csv(cpath, index=False)
    return jpath, cpath


def _md_table(df: pd.DataFrame, floatfmt: str = "{:.3f}") -> str:
    head = "| " + " | ".join(map(str, df.columns)) + " |"
    sep = "|" + "|".join("---" for _ in df.columns) + "|"
    body = ["| " + " | ".join(floatfmt.format(v) if isinstance(v, float) else str(v) for v in row) + " |"
            for row in df.itertuples(index=False)]
    return "\n".join([head, sep, *body])


def backtest_markdown(season: str, metrics: pd.DataFrame, by_pos: pd.DataFrame, sims: pd.DataFrame,
                      charts: dict[str, str]) -> str:
    from predictor.backtest import SOURCES

    totals = (sims.groupby("source").agg(points=("points", "sum"), hits=("hits", "sum"),
                                         transfers=("transfers", "sum"))
              .reindex(["model", "rolling_5", "fpl_xp"]).dropna().reset_index())
    totals["source"] = totals["source"].map(SOURCES)
    lines = [
        f"# Backtest — {season}",
        "",
        "Walk-forward: the model is retrained every 4 gameweeks on everything before, and predicts the",
        "next gameweeks using only data available before each deadline.",
        "",
        "## Prediction quality (per player per gameweek)",
        "",
        _md_table(metrics),
        "",
        "> **About the FPL xP column.** The historical `xP` in the vaastav dataset was recorded *after* each",
        "> gameweek: when a player hauls (13+ pts), his xP for that same week roughly doubles versus the week",
        "> before. It therefore knows the result and is **not a fair pre-deadline baseline**. It's shown for",
        "> reference only. The fair baseline is the rolling 5-GW average.",
        "",
        "### Model error by position (players who played)",
        "",
        _md_table(by_pos.reset_index(), "{:.2f}"),
        "",
        "## Decision quality — a whole season managed by the optimizer",
        "",
        "Start at GW1 with £100m, 1-week horizon, max 1 hit per week, no chips, real auto-subs.",
        "",
        _md_table(totals, "{:.0f}"),
        "",
    ]
    for title, path in charts.items():
        lines += [f"### {title}", "", f"![{title}]({path})", ""]
    return "\n".join(lines)
