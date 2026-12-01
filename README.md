# 🏆 Mech Peeps FPL Dashboard

A Streamlit dashboard for the **Mech Peeps** Fantasy Premier League mini-league (league `799250`):
weekly results, the season-long race, and a page for every manager.

| Gameweek | Season | Manager |
|---|---|---|
| ![Gameweek tab](docs/1_gameweek.png) | ![Season tab](docs/2_season.png) | ![Manager tab](docs/3_manager.png) |

*Screenshots use the made-up sample data in `sample_data/`.*

## What's in it

**🗓️ Gameweek**: league average vs the FPL average, highest score, chips played, transfer hits;
a gold/silver/bronze podium; biggest climber and faller; the full results table (net of hits, with
captain, chip, league position and movement); captaincy with each captain's return and the best/worst call.

**📈 Season**: points race (points behind the leader), league-position chart, Manager of the Week
tally, fun awards (most consistent, bench warmer, hit-taker), and a season stats table.

**👤 Manager**: any manager's position, total, overall rank and best week; points per GW vs the
league average; position over time; captain history; chips used and still available.

Rankings follow FPL's convention: ties share a place and the next is skipped (61, 61, 60 → 4=, 4=, 6).
Every ranking uses **net points** (after transfer hits).

## Run it locally

```bash
pip install -r requirements.txt
streamlit run fpl_dashboard.py
```

No FPL login is needed. The app reads the public FPL API.

**Offline demo** (no internet needed, made-up league):

```bash
python scripts/make_sample_data.py
FPL_FIXTURES_DIR=sample_data streamlit run fpl_dashboard.py
```

## League ID

The app is set up for Mech Peeps (`799250`). To point it elsewhere, use either of these:

- `.streamlit/secrets.toml` → `LEAGUE_ID = "123456"` (see `secrets.toml.example`), or
- environment variable `FPL_LEAGUE_ID=123456`.

The page title and sidebar use the league's name from FPL, so nothing else needs changing.

### Dashboards for more than one league

Use this same repo for every league. On Streamlit Community Cloud, create one app per league
(same repo and branch, a different app URL). Streamlit allows only one app per
repo + branch + main file, so use `fpl_dashboard.py` for the first league and
`league_dashboard.py` (a thin wrapper around it) for the next, and in each app's
*Advanced settings → Secrets* put that league's ID, e.g. `LEAGUE_ID = "123456"`.
Every push to `main` updates all of them.

Your league ID is the number in the league's URL on the FPL site:
`fantasy.premierleague.com/leagues/799250/standings/c`.

## Deploy (Streamlit Community Cloud, free)

1. Push this repo to GitHub.
2. Go to [share.streamlit.io](https://share.streamlit.io) → **Create app** → pick this repo and branch.
3. Main file: `fpl_dashboard.py`. Under *Advanced settings*, choose Python 3.12.
4. Deploy. If the repo already had an app deployed, it redeploys automatically on push.

Free apps sleep after a period of no visitors. The first visitor after that waits for it to wake up.
A `Dockerfile` is included, so the app can move to Cloud Run or Render later without code changes.

## How it works

```
fpl_dashboard.py      Streamlit entry: sidebar, header, tabs
fpl/api.py            FPL API client: retries, timeouts, pagination, concurrent fetches
fpl/data.py           Cached loaders (5 min while a GW is live, 24 h for finished GWs)
fpl/metrics.py        All calculations as pure pandas functions (unit-tested)
fpl/charts.py         Altair charts
fpl/views/            One module per tab (next_gw.py shows the predictor's plan)
predictor/            Weekly team predictor (see below)
scripts/              Sample-data generator
tests/                pytest suite (no network needed)
```

- **One request per manager for the whole season** (`/entry/{id}/history/`) gives points, hits,
  bench points, ranks and chips for every gameweek.
- Captains come from `/entry/{id}/event/{gw}/picks/` (selected GW only), and their returns from
  `/event/{gw}/live/`. If a captain blanks in a finished GW, the vice-captain's return is shown.
- Requests run 8 at a time, with automatic retries on rate limits and server errors.
- **↻ Refresh data** in the sidebar clears the cache.

## 🔮 Weekly team predictor (Manager of the Week)

`predictor/` is a separate engine that tells you, before each deadline, which transfers to make,
who to start, who to captain, whether to play a chip, and **your chance of winning Manager of the Week**
in your league. The dashboard's **🔮 Next GW** tab shows its latest plan.

### How it works

1. **Data**: five past seasons of gameweek data from
   [vaastav/Fantasy-Premier-League](https://github.com/vaastav/Fantasy-Premier-League) for training, plus
   this season live from the FPL API (player histories, fixtures, injuries, your squad, your rivals' teams).
2. **Features**: recent form (last 3/5/10 games: points, minutes, xG, xA, defensive contributions, bonus),
   team attack/defence form for both sides, home/away, double/blank gameweeks, price. Every feature for
   gameweek *t* uses only data from before *t* (a test enforces this).
3. **Two-stage model (LightGBM)**: first *will he play?* (0 / 1-59 / 60+ minutes), then *how many points if he
   does?* Expected points combine the two. Real past errors are kept so each player gets a spread of
   possible scores, not just an average.
4. **Optimizer (integer programme, PuLP + HiGHS)**: picks transfers, XI, bench order and captain over the
   next 3 gameweeks within every FPL rule (£ budget with real selling prices, 2/5/5/3, max 3 per club,
   valid formations, -4 per extra transfer, banked free transfers, chips).
5. **Manager-of-the-Week layer**: works out how many of your rivals own and captain each player,
   builds "differential" variants of the best plan, then plays the gameweek 10,000 times for you and every
   rival (with teammates' scores linked and real auto-subs) to estimate your chance of finishing first.

Modes: `season` (most expected points), `motw` (highest chance of winning the week), and
`balanced` (default: best chance of winning among plans within 2 points of the best expected score).

### Run it

```bash
pip install -r requirements-ml.txt
python -m predictor update-data          # download history (~30 MB, once)
python -m predictor train                # ~1 minute
python -m predictor recommend --entry YOUR_TEAM_ID
```

Your team ID is the number in `fantasy.premierleague.com/entry/<ID>/event/<GW>`.
You can also set `FPL_ENTRY_ID` instead of passing `--entry`.
Useful flags: `--mode season|balanced|motw`, `--horizon 3`, `--free-transfers N` (the estimate can be off
after chips), `--max-hits 1`, `--league 799250`.

It prints the plan and saves `recommendations/gwNN.json` (+ `latest.json`, read by the dashboard) and
`predictions/gwNN.csv` (every player's minutes probabilities and expected points).

Other commands:

```bash
python -m predictor backtest --season 2025-26   # walk-forward report -> reports/
python -m predictor motw-backtest --entry ID    # this season: engine vs what you actually did
```

### Automate it

`.github/workflows/weekly-plan.yml` runs daily and, when a deadline is within 36 hours, retrains, makes the
plan and commits it (which also updates the dashboard tab). Add a repository **variable** `FPL_ENTRY_ID`
(Settings → Secrets and variables → Actions → Variables). Optional: `FPL_LEAGUE_ID`, `PLAN_MODE`.
You can also run it by hand from the Actions tab. If the FPL API refuses requests from GitHub's servers,
run `recommend` on your own computer and commit `recommendations/latest.json`.

### How good is it?

Walk-forward backtests (`reports/backtest_2025-26.md`, `reports/backtest_2023-24.md`), retraining every
4 gameweeks and using only pre-deadline data:

| Season | Model MAE (players who played) | Rolling-form MAE | Season managed by the optimizer (no chips): model | … with rolling form |
|---|---|---|---|---|
| 2025-26 | 2.02 | 2.27 | **2,097 pts** | 1,739 pts |
| 2023-24 | 1.98 | 2.19 | **2,122 pts** | 2,022 pts |

The historical FPL `xP` column looks better, but it was recorded *after* each gameweek (it already knows
who hauled), so it isn't a fair comparison. FPL is noisy: a good model tilts the odds, it doesn't
guarantee weekly wins. The baseline chance of winning a week in a league of *N* is about 1/*N*.

Known limits: rivals are simulated with last week's team (new picks are hidden until the deadline);
free transfers are estimated; `motw-backtest` uses today's prices and no historical injury news.

## Tests

```bash
pip install -r requirements-dev.txt -r requirements-ml.txt
ruff check .
pytest
```

CI runs both on every push (`.github/workflows/ci.yml`).

## Notes

This uses the **unofficial** public FPL API, which can change between seasons. If something breaks
at the start of a season, check the field names in `fpl/api.py` and `fpl/metrics.py`.
The API also returns 503 while FPL updates between gameweeks. The app shows a "try again" message when that happens.
