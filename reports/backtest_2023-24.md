# Backtest — 2023-24

Walk-forward: the model is retrained every 4 gameweeks on everything before, and predicts the
next gameweeks using only data available before each deadline.

## Prediction quality (per player per gameweek)

| source | MAE (all players) | MAE (players who played) | RMSE (played) | Rank corr. (played) | Avg actual pts of weekly top-50 picks |
|---|---|---|---|---|---|
| Our model | 0.967 | 1.975 | 3.004 | 0.381 | 4.255 |
| FPL xP (recorded after the GW, not a fair test) | 0.826 | 1.720 | 2.503 | 0.581 | 5.853 |
| Rolling 5-GW average | 1.019 | 2.191 | 3.261 | 0.292 | 3.698 |

> **About the FPL xP column.** The historical `xP` in the vaastav dataset was recorded *after* each
> gameweek: when a player hauls (13+ pts), his xP for that same week roughly doubles versus the week
> before. It therefore knows the result and is **not a fair pre-deadline baseline**. It's shown for
> reference only. The fair baseline is the rolling 5-GW average.

### Model error by position (players who played)

| position | MAE (model, played) |
|---|---|
| GK | 2.17 |
| DEF | 2.04 |
| MID | 1.84 |
| FWD | 2.17 |

## Decision quality — a whole season managed by the optimizer

Start at GW1 with £100m, 1-week horizon, max 1 hit per week, no chips, real auto-subs.

| source | points | hits | transfers |
|---|---|---|---|
| Our model | 2122 | 10 | 47 |
| Rolling 5-GW average | 2022 | 20 | 57 |
| FPL xP (recorded after the GW, not a fair test) | 2772 | 29 | 66 |

### Calibration

![Calibration](backtest_2023-24_calibration.png)

### Cumulative points

![Cumulative points](backtest_2023-24_season.png)
