# `ensemble_21d_v3`

Author: Ligang Yan. The stock picking of `strategies/ensemble_21d/` (by Hyunsook Youn), held the way the research in
`strategies/ensemble_21d_v2/` found best, in the simplest code that does it.

## How it makes money

Every day a machine-learning model (LightGBM and logistic regression, retrained each January on past data only) ranks
every US stock by its expected return over the next 21 trading days. The strategy:

1. **buys** a stock when it enters the top 1%, if it trades at least $10M a day;
2. **holds** it at least 30 days, and **sells** it once it falls out of the top 10%;
3. **sizes** every holding by 1 / its volatility (calm stocks get more), trades daily, never borrows;
4. **steps out**: if the whole portfolio falls 15% below its high, it sells everything and waits 21 trading days.

## Results

After costs that depend on each stock's liquidity (`research.ipynb`):

| | ensemble_21d | **v3** | SPY |
|---|---|---|---|
| 2020–2025 annual return / Sharpe / max drawdown | 7.8% / 0.45 / −42.8% | **13.0% / 0.86 / −23.0%** | 14.9% / 0.77 / −33.7% |
| 2012–2019 annual return / Sharpe / max drawdown | **14.7%** / 1.06 / −20.3% | 12.3% / 1.05 / **−16.4%** | 14.6% / 1.13 / −19.3% |
| stocks held, average (2020–25 / 2012–19) | 605 / 564 | **80 / 54** | |

v3 is easier to hold and cheaper to trade than the original in both periods, at a better Sharpe ratio in 2020–2025
and about the same in 2012–2019.
Its higher return shows only in 2020–2025, where the research was done; in 2012–2019, the check, the original earned
more. 2026 is kept aside as the final test: without `end`, a backtest runs into it.

```bash
uv run ql backtest ensemble_21d_v3 --param start=2020-01-02 --param end=2025-12-31   # the research period
uv run ql backtest ensemble_21d_v3 --param start=2012-01-03 --param end=2019-12-31   # the check period
```

## Files

| File | What it is |
|---|---|
| `main.py` | wires the four steps of the QC framework, trains the yearly model |
| `alpha.py` | 1. Alpha: buy / hold / sell |
| `portfolio.py` | 2. Portfolio construction: 1 / volatility, never borrowing |
| `risk.py` | 3. Risk: the drawdown cut |
| `ensemble.py` | the model; a byte-for-byte copy of v2's, so the yearly models saved there are reused |
| `research.ipynb` | from ensemble_21d to v3 step by step, with figures; the research behind each step is in `../ensemble_21d_v2/` |

Parameters (`config.json`): `top` 0.01, `keep` 0.10, `min_hold` 30, `min_adv` 10000000, `drawdown_cut` 0.15.
