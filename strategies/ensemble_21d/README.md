# `ensemble_21d`

Author: Hyunsook Youn

**Conclusion**: Not worth trading as it is. 2012-01 .. 2026-12 on the platform it made 12.90% a year (Sharpe 0.76,
max drawdown -42%) against SPY's 14.59%. It beat SPY in 2012-2020 (16.0% vs 15.0%) and fell behind from 2021
(8.3% vs 13.7%), the same picture as the research, so the research result holds under real fills and fees.

## How it makes money

Buy the top 10% of stocks by an ensemble of LightGBM and logistic regression rankings of the next 21 trading days,
holding each pick about 21 trading days. The two models pick different stocks (LightGBM finds the bigger winners,
logistic regression the steadier ones), so their average is steadier than either.

## How it works

1. **Alpha** (`Ensemble21dAlpha`): every trading day it scores the day's universe with the newest yearly model and
   emits an UP insight lasting 30 calendar days (about 21 trading days) for each stock in the top 10% by ensemble.
2. **Portfolio construction** (`BandedEqualWeighting`): equal weight across every stock with a live insight (the
   union of the last ~21 trading days' picks, about 600 stocks). A holding within half to one and a half times its
   target is not traded, which cut fees about 9x. No new target below $1 (the universe's price floor), so a bad
   close in the data can't size a slot into a million shares. It values the portfolio once per day instead of once per target,
   which took the full backtest from over a day to about 30 minutes with the same results.
3. **Risk management**: `MaximumSecurityWeight(0.1)`. No stop loss.
4. **Execution**: `ImmediateExecutionModel`, orders fill at the next open.

### The model (`ensemble.py`), trained inside the backtest

Every January (and on the backtest's first day) `retrain` trains a new model with `self.train` and
`self.training_data`, on rows whose 21-day answer was already known: every score is out of sample.

| Model | Inputs | Target |
| --- | --- | --- |
| LightGBM | the 25 `short_v1` features, raw values, the same tree settings as `short_v1`, 300 rounds | rank of the next 21 trading days' return within the day |
| Logistic regression (C=0.1) | 10 features (`rsi_14`, `momentum_12_1`, `vol_20d`, `volume_5d`, `roic`, `ret_1d`, `profit_stability`, `gross_profitability`, `sue`, `log_cap`) as day ranks | beats the day's median |
| Ensemble | average of the two scores' day ranks | |

- **Walk-forward**: the model for year Y learns from rating days 2008 onward whose answer was known before Y starts
  (`training_data` leaves out the newest 21 rating days), one day in every 5; each model is trained on all five
  samplings (phases) and their scores are averaged. Scores start in 2012.
- **Backtests only**: `self.train` raises in live mode, and lightgbm and scikit-learn are dev dependencies, so outputs
  and paper trading stay off.
- The same training rule as research's `walk_forward`: the logistic regression scores match the research version
  exactly; LightGBM's match up to its row sampling (correlation 0.97), since the rows come in another order.

## Results

```bash
uv run ql backtest ensemble_21d
```

2012-01-03 .. 2026-12-03, defaults, $1M start, fills at the next open, IB fees (local run with the yearly training, about
50 minutes):

| | ensemble_21d | SPY |
| --- | --- | --- |
| Annual return | 12.90% | 14.59% |
| Sharpe | 0.76 | |
| Max drawdown | -42.1% | |
| Annual return 2012-2020 | 16.0% | 15.0% |
| Annual return 2021-2026 | 8.3% | 13.7% |
| Turnover a year | 852% | |
| Fills / fees | 74,806 / $99,274 | |

By year (%):

| | 2012 | 2013 | 2014 | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| ensemble_21d | 20.3 | 41.9 | 9.0 | -0.4 | 16.2 | 21.7 | -2.4 | 27.0 | 16.9 | 20.6 | -17.5 | 19.4 | 15.2 | 5.1 | 11.4 |
| SPY | 14.2 | 32.3 | 13.5 | 1.2 | 12.0 | 21.7 | -4.6 | 31.2 | 18.3 | 28.7 | -18.2 | 26.2 | 24.9 | 17.7 | 9.2 |

The platform number (12.90%) is close to the research backtest (12.7%), so the simple research costs were about
right. The weak years since 2021 are the years the biggest stocks led the market, which an equal weight across
~600 stocks cannot follow.
