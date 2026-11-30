"""Command line: python -m predictor <command>

  update-data     download historical seasons -> data/processed/history.parquet
  train           train the points model -> models/
  backtest        walk-forward backtest for a past season -> reports/
  recommend       this week's plan -> recommendations/ and predictions/
  motw-backtest   how the engine would have done in your league this season
  deadline-check  exit 0 if the next deadline is within N hours (used by GitHub Actions)
"""

from __future__ import annotations

import argparse
import logging
import os
import sys

import pandas as pd

from predictor import config


def _entry(value: str | None) -> int:
    if not value:
        sys.exit("Give your FPL team ID with --entry or the FPL_ENTRY_ID environment variable.")
    return int(value)


def cmd_update_data(args) -> None:
    from predictor.data import history

    seasons = [*config.TRAIN_SEASONS, *([] if args.no_current else [config.CURRENT_SEASON])]
    hist = history.build_history(seasons)
    print(f"History: {len(hist):,} player-fixture rows, seasons {sorted(hist['season'].unique())}")


def cmd_train(args) -> None:
    from predictor import features
    from predictor.data import history
    from predictor.models import PointsModel

    hist = history.load_history()
    tf = features.training_frame(hist)
    seasons = sorted(tf["season"].unique())
    holdout = config.TRAIN_SEASONS[-1]
    # 1) out-of-sample residuals: train on seasons before the hold-out season, predict it
    pre = PointsModel.fit(tf[tf["season"] < holdout])
    test = tf[tf["season"] == holdout]
    scored = test.join(pre.predict(test))
    # 2) final model on everything
    model = PointsModel.fit(tf)
    model.set_residuals(scored)
    played = scored[scored["band"] > 0]
    import numpy as np

    pred = np.where(played["band"] == 2, played["e2"], played["e1"])
    model.meta.update({
        "holdout_season": holdout,
        "holdout_mae_ev_all": float((scored["total_points"] - scored["ev"]).abs().mean()),
        "holdout_mae_given_minutes": float(np.abs(played["total_points"] - pred).mean()),
        "seasons": seasons,
    })
    model.save()
    print(f"Trained on {len(tf):,} rows ({', '.join(seasons)}). Hold-out {holdout} "
          f"MAE {model.meta['holdout_mae_ev_all']:.3f}. Saved to {config.MODELS_DIR}/")


def cmd_backtest(args) -> None:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    from predictor import backtest, features, report
    from predictor.data import history

    hist = history.load_history()
    tf = features.training_frame(hist)
    oof = backtest.walk_forward(tf, args.season, step=args.step)
    pg = backtest.player_gw(oof)
    metrics = backtest.prediction_metrics(pg)
    by_pos = backtest.by_position(pg)
    sims = pd.concat([backtest.season_sim(pg, s) for s in ("model", "rolling_5", "fpl_xp")])
    out = config.REPORTS_DIR
    out.mkdir(parents=True, exist_ok=True)
    charts = {}
    cal = backtest.calibration(pg)
    fig, ax = plt.subplots(figsize=(5, 4))
    ax.plot(cal["predicted"], cal["actual"], "o-", color="#1F7A4D", label="Model")
    lim = max(cal["predicted"].max(), cal["actual"].max()) + 0.5
    ax.plot([0, lim], [0, lim], "--", color="#999", label="Perfect")
    ax.set_xlabel("Predicted points (decile average)")
    ax.set_ylabel("Actual points")
    ax.set_title(f"Calibration — {args.season}")
    ax.legend()
    fig.tight_layout()
    name = f"backtest_{args.season}_calibration.png"
    fig.savefig(out / name, dpi=120)
    charts["Calibration"] = name
    fig, ax = plt.subplots(figsize=(7, 4))
    for src, g in sims.groupby("source"):
        ax.plot(g["gw"], g["points"].cumsum(), label=backtest.SOURCES.get(src, src))
    ax.set_xlabel("Gameweek")
    ax.set_ylabel("Cumulative points")
    ax.set_title(f"Optimizer season — {args.season}")
    ax.legend()
    fig.tight_layout()
    name = f"backtest_{args.season}_season.png"
    fig.savefig(out / name, dpi=120)
    charts["Cumulative points"] = name
    md = report.backtest_markdown(args.season, metrics, by_pos, sims, charts)
    (out / f"backtest_{args.season}.md").write_text(md)
    print(md)


def cmd_recommend(args) -> None:
    from predictor import report
    from predictor.recommend import recommend

    result = recommend(_entry(args.entry), args.league, mode=args.mode, horizon=args.horizon,
                       free_transfers=args.free_transfers, max_hits=args.max_hits, n_sims=args.sims)
    report.print_recommendation(result["report"])
    j, c = report.save_recommendation(result)
    print(f"Saved {j} and {c}")


def cmd_motw_backtest(args) -> None:
    from predictor import motw_backtest

    df = motw_backtest.run(_entry(args.entry), args.league, mode=args.mode)
    print(df.to_string(index=False))
    if not df.empty:
        print(f"\nYou won {int(df['you_won'].sum())} week(s); the engine would have won "
              f"{int(df['engine_would_win'].sum())} of {len(df)}. Avg score: you {df['your_score'].mean():.1f}, "
              f"engine {df['engine_score'].mean():.1f}.")
    out = config.REPORTS_DIR / "motw_backtest.csv"
    df.to_csv(out, index=False)
    print(f"Saved {out}")


def cmd_deadline_check(args) -> None:
    from fpl import config as fpl_config
    from fpl.api import FPLClient
    from predictor.data import live

    ev = live.next_gameweek(FPLClient(fixtures_dir=fpl_config.get_fixtures_dir()).bootstrap())
    hours = (pd.Timestamp(ev["deadline_time"]) - pd.Timestamp.now(tz="UTC")).total_seconds() / 3600
    print(f"GW{ev['id']} deadline in {hours:.1f} h")
    sys.exit(0 if 0 < hours <= args.hours else 1)


def main(argv: list[str] | None = None) -> None:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "WARNING"), format="%(levelname)s %(message)s")
    p = argparse.ArgumentParser(prog="python -m predictor", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("update-data", help="download historical data")
    s.add_argument("--no-current", action="store_true",
                   help="skip this season (by default its first GWs are used for training; "
                        "recommend always reloads this season from the live API)")
    s.set_defaults(func=cmd_update_data)

    s = sub.add_parser("train", help="train the points model")
    s.set_defaults(func=cmd_train)

    s = sub.add_parser("backtest", help="walk-forward backtest for a past season")
    s.add_argument("--season", default=config.TRAIN_SEASONS[-1])
    s.add_argument("--step", type=int, default=4, help="retrain every N gameweeks")
    s.set_defaults(func=cmd_backtest)

    for name, func, helptext in (("recommend", cmd_recommend, "this week's plan"),
                                 ("motw-backtest", cmd_motw_backtest, "engine vs your league this season")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--entry", default=config.DEFAULT_ENTRY_ID, help="your FPL team ID (or FPL_ENTRY_ID)")
        s.add_argument("--league", default=config.DEFAULT_LEAGUE_ID)
        s.add_argument("--mode", choices=["season", "balanced", "motw"], default="balanced")
        s.set_defaults(func=func)
        if name == "recommend":
            s.add_argument("--horizon", type=int, default=config.HORIZON)
            s.add_argument("--free-transfers", type=int, default=None)
            s.add_argument("--max-hits", type=int, default=1)
            s.add_argument("--sims", type=int, default=config.N_SIMS)

    s = sub.add_parser("deadline-check", help="exit 0 if the next deadline is within --hours")
    s.add_argument("--hours", type=float, default=36)
    s.set_defaults(func=cmd_deadline_check)

    args = p.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
