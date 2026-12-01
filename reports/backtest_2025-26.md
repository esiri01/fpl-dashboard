# Backtest — 2025-26

Walk-forward: the model is retrained every 4 gameweeks on everything before, and predicts the
next gameweeks using only data available before each deadline.

## Prediction quality (per player per gameweek)

| source | MAE (all players) | MAE (players who played) | RMSE (played) | Rank corr. (played) | Avg actual pts of weekly top-50 picks |
|---|---|---|---|---|---|
| Our model | 0.989 | 2.020 | 2.958 | 0.349 | 4.122 |
| FPL xP (recorded after the GW, not a fair test) | 1.086 | 2.663 | 3.847 | 0.074 | 2.358 |
| Rolling 5-GW average | 1.057 | 2.266 | 3.265 | 0.264 | 3.736 |

> **About the FPL xP column.** The historical `xP` in the vaastav dataset was recorded *after* each
> gameweek: when a player hauls (13+ pts), his xP for that same week roughly doubles versus the week
> before. It therefore knows the result and is **not a fair pre-deadline baseline**. It's shown for
> reference only. The fair baseline is the rolling 5-GW average.

### Model error by position (players who played)

| position | MAE (model, played) |
|---|---|
| GK | 2.19 |
| DEF | 2.22 |
| MID | 1.83 |
| FWD | 2.06 |

## Decision quality — a whole season managed by the optimizer

Start at GW1 with £100m, 1-week horizon, max 1 hit per week, no chips, real auto-subs.

| source | points | hits | transfers |
|---|---|---|---|
| Our model | 2097 | 6 | 43 |
| Rolling 5-GW average | 1739 | 22 | 59 |
| FPL xP (recorded after the GW, not a fair test) | 2113 | 9 | 43 |

### Calibration

![Calibration](backtest_2025-26_calibration.png)

### Cumulative points

![Cumulative points](backtest_2025-26_season.png)
