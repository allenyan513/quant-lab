# `ensemble_21d`

Author: Hyunsook Youn

**Conclusion**: Not worth trading as it is. 2012-01 .. 2026-11 on the platform it made 12.85% a year (Sharpe 0.77,
max drawdown -41%) against SPY's 14.60%. It beat SPY in 2012-2020 (15.9% vs 15.0%) and fell behind from 2021
(8.6% vs 14.0%), the same picture as the research, so the research result holds under real fills and fees.

## How it makes money

Buy the top 10% of stocks by an ensemble of LightGBM and logistic regression rankings of the next 21 trading days,
holding each pick about 21 trading days. The two models pick different stocks (LightGBM finds the bigger winners,
logistic regression the steadier ones), so their average is steadier than either.

## How it works

1. **Alpha** (`Ensemble21dAlpha`): every trading day it reads the newest day of `data/mine/ensemble_21d_scores` and
   emits an UP insight lasting 30 calendar days (about 21 trading days) for each stock in the top 10% by ensemble.
2. **Portfolio construction** (`BandedEqualWeighting`): equal weight across every stock with a live insight (the
   union of the last ~21 trading days' picks, about 600 stocks). A holding within half to one and a half times its
   target is not traded, which cut fees about 9x. It values the portfolio once per day instead of once per target,
   which took the full backtest from over a day to about 30 minutes with the same results.
3. **Risk management**: `MaximumSecurityWeight(0.1)`. No stop loss.
4. **Execution**: `ImmediateExecutionModel`, orders fill at the next open.

### The score table `data/mine/ensemble_21d_scores`

Made by `build_scores.py` (about 20 minutes), because the engine cannot train models inside a backtest yet (roadmap,
Framework 1):

| Model | Inputs | Target |
| --- | --- | --- |
| LightGBM | the 25 `short_v1` features, raw values, the same tree settings as `short_v1` (in build_scores.py), 300 rounds | rank of the next 21 trading days' return within the day |
| Logistic regression (C=0.1) | 10 features (`rsi_14`, `momentum_12_1`, `vol_20d`, `volume_5d`, `roic`, `ret_1d`, `profit_stability`, `gross_profitability`, `sue`, `log_cap`) as day ranks | beats the day's median |
| Ensemble | average of the two scores' day ranks | |

- **Walk-forward**: the model for year Y trains only on rating days whose 21-day answer was known before Y starts
  (gap 21 trading days), one day in every 5, five samplings averaged. Scores start in 2012, so every score in the
  table is out of sample.
- **known_date**: none, so a row counts as known after the close of its date; the strategy acts on it the next day.
- Only rows in each day's top 30% are kept. The table ends 21 trading days before the data does (the last days have
  no answer yet in the research dataset), so this is a backtest-only strategy for now.

## Results

```bash
uv run --with scikit-learn python strategies/ensemble_21d/build_scores.py   # once
uv run ql backtest ensemble_21d
```

2012-01-03 .. 2026-11, defaults, $1M start, fills at the next open, IB fees (local run, about 30 minutes):

| | ensemble_21d | SPY |
| --- | --- | --- |
| Annual return | 12.85% | 14.60% |
| Sharpe | 0.77 | |
| Max drawdown | -41.1% | |
| Annual return 2012-2020 | 15.9% | 15.0% |
| Annual return 2021-2026 | 8.6% | 14.0% |
| Turnover a year | 853% | |
| Fills / fees | 74,989 / $98,491 | |

By year (%):

| | 2012 | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ensemble_21d | 19.7 | 40.7 | 9.4 | -0.8 | 15.7 | 20.9 | -2.3 | 26.8 | 19.0 | 20.0 | -18.0 | 20.2 | 16.4 | 5.4 | 10.6 |
| SPY | 14.2 | 32.3 | 13.5 | 1.2 | 12.0 | 21.7 | -4.6 | 31.2 | 18.3 | 28.7 | -18.2 | 26.2 | 24.9 | 17.7 | 9.2 |

The platform number (12.85%) is close to the research backtest (12.7%), so the simple research costs were about
right. The weak years since 2021 are the years the biggest stocks led the market, which an equal weight across
~600 stocks cannot follow.
