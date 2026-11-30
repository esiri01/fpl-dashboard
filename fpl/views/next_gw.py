"""🔮 Next GW tab: shows the predictor's latest plan.

Reads recommendations/latest.json (written by ``python -m predictor recommend``), so the
dashboard needs none of the ML libraries.
"""

from __future__ import annotations

import json
from pathlib import Path

import altair as alt
import pandas as pd
import streamlit as st

from fpl import config, data
from fpl.ui import Context, e, html

ROOT = Path(__file__).resolve().parents[2]
REC_DIR = ROOT / "recommendations"
PRED_DIR = ROOT / "predictions"


def _load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _player_card(p: dict, cap_id: int, vice_id: int) -> str:
    badge = " (C)" if p["id"] == cap_id else " (VC)" if p["id"] == vice_id else ""
    border = config.ACCENT if badge == " (C)" else "#E1E4DE"
    return (f'<div class="pf-card" style="text-align:center;padding:.55rem .4rem;border-color:{border}">'
            f'<div style="font-weight:600">{e(p["name"])}{badge}</div>'
            f'<div class="pf-sub">{e(p["team"])} · £{p["price"]:.1f}m</div>'
            f'<div style="font-weight:700;color:{config.ACCENT}">{p["ev"]:.1f} xP</div></div>')


def _pitch(rec: dict) -> None:
    cap, vice = rec["captain"]["id"], rec["vice_captain"]["id"]
    for pos in ("GK", "DEF", "MID", "FWD"):
        row = [p for p in rec["starting_xi"] if p["position"] == pos]
        pad = (5 - len(row)) / 2
        cols = st.columns([pad + 0.001, *([1] * len(row)), pad + 0.001])
        for col, p in zip(cols[1:-1], row, strict=False):
            with col:
                html(_player_card(p, cap, vice))
        st.write("")
    st.caption("Bench (in auto-sub order): " + " · ".join(
        f"{i + 1}. {p['name']} ({p['ev']:.1f})" for i, p in enumerate(rec["bench"])))


def _transfers(rec: dict) -> None:
    t = rec["transfers"]
    st.subheader("Transfers")
    if not t["in"]:
        st.info(f"No transfers — roll it ({rec['free_transfers']} free transfer(s) available).")
        return
    for o, i in zip(t["out"], t["in"], strict=False):
        why = "".join(f"<li>{e(r)}</li>" for r in i.get("reasons", []))
        html(f'<div class="pf-callout good" style="margin-bottom:.5rem"><b>OUT</b> {e(o["name"])} £{o["price"]:.1f}m'
             f' &nbsp;→&nbsp; <b>IN</b> {e(i["name"])} £{i["price"]:.1f}m<ul style="margin:.3rem 0 0 1rem">{why}</ul></div>')
    st.caption(f"Hits: {t['hits']} · bank after £{t['bank_after']:.1f}m · free transfers before: {rec['free_transfers']}")


def _last_week(ctx: Context, gw: int) -> None:
    prev = _load(REC_DIR / f"gw{gw:02d}.json")
    event = next((ev for ev in ctx.events if ev["id"] == gw), None)
    if not prev or not event or not event.get("finished"):
        return
    live = data.load_live(gw, True) or {}
    actual = {int(x["id"]): x["stats"]["total_points"] for x in live.get("elements", [])}
    rows = [{"player": p["name"], "predicted": p["ev"], "actual": actual.get(p["id"], 0)}
            for p in prev["starting_xi"]]
    df = pd.DataFrame(rows).melt("player", var_name="kind", value_name="points")
    st.subheader(f"How last week's plan did (GW{gw})")
    chart = (alt.Chart(df).mark_bar().encode(
        x=alt.X("player:N", sort=None, title=None), xOffset="kind:N",
        y=alt.Y("points:Q", title="Points"),
        color=alt.Color("kind:N", scale=alt.Scale(range=["#9AA3A0", config.ACCENT]), title=None),
        tooltip=["player", "kind", "points"]).properties(height=260))
    st.altair_chart(chart, use_container_width=True)


def render(ctx: Context) -> None:
    rec = _load(REC_DIR / "latest.json")
    if rec is None:
        st.info("No plan yet. Run `python -m predictor recommend --entry <your team ID>` "
                "(or let the weekly GitHub Action run) and commit `recommendations/latest.json`.")
        return
    if str(rec.get("league_id")) != str(ctx.league_id):
        st.info("The latest plan was made for a different league.")
        return

    html(f'<div class="pf-eyebrow">Plan for gameweek {rec["gameweek"]} · mode: {e(rec["mode"])} · '
         f'generated {e(str(rec["generated_at"])[:16].replace("T", " "))} UTC</div>')
    st.write("")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Expected points", f"{rec['expected_points']:.1f}")
    c2.metric("Chance of MotW", f"{rec['p_win_motw']:.0%}",
              help=f"Simulated against {rec['rivals_simulated']} rivals' latest teams.")
    c3.metric("Chance of top 3", f"{rec['p_top3']:.0%}")
    lo, hi = rec["score_range_p10_p90"]
    c4.metric("Likely score range", f"{lo}–{hi}", help="10th to 90th percentile of simulated scores.")

    left, right = st.columns([3, 2])
    with left:
        st.subheader("Recommended XI")
        _pitch(rec)
    with right:
        _transfers(rec)
        st.subheader("Captain options")
        caps = pd.DataFrame(rec["captain_options"]).rename(columns={
            "name": "Player", "ev": "xP", "league_cap_share": "Rivals captaining", "p_win": "P(win MotW)"})
        st.dataframe(caps, hide_index=True, width="stretch", column_config={
            "Rivals captaining": st.column_config.NumberColumn(format="percent"),
            "P(win MotW)": st.column_config.NumberColumn(format="percent"),
            "xP": st.column_config.NumberColumn(format="%.2f")})

    st.subheader("Options")
    alt_rows = [{"Plan": k.title(), "EV": a["ev"], "P(win)": a["p_win"], "Captain": a["captain"],
                 "Transfers": ", ".join(f"{o} → {i}" for o, i in zip(a["transfers_out"], a["transfers_in"], strict=False)) or "none"}
                for k, a in rec["alternatives"].items()]
    st.dataframe(pd.DataFrame(alt_rows), hide_index=True, width="stretch",
                 column_config={"P(win)": st.column_config.NumberColumn(format="percent")})
    if rec.get("chips"):
        chips = pd.DataFrame(rec["chips"])[["chip", "ev_gain_over_horizon", "p_win", "suggest"]].rename(columns={
            "chip": "Chip", "ev_gain_over_horizon": "Extra points (horizon)", "p_win": "P(win) if played",
            "suggest": "Worth considering"})
        st.dataframe(chips, hide_index=True, width="stretch",
                     column_config={"P(win) if played": st.column_config.NumberColumn(format="percent")})
    for w in rec.get("warnings", []):
        st.warning(w)
    _last_week(ctx, int(rec["gameweek"]) - 1)
    st.caption(" ".join(rec.get("notes", [])))
