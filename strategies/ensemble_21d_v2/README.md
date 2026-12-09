# `ensemble_21d_v2`

Author: Ligang Yan. Copied from `strategies/ensemble_21d/`: the same yearly model and daily scores; this copy researches
how the picks are held (portfolio construction and risk).

**Conclusion** (2020–2025, 2026 kept for the final check): the default since 2026-12-09 is research_03's **H**. It earns
11.9% a year (8.2% in 2021–2025), with a Sharpe ratio of 0.66 and a max drawdown of −38.6%. That is as much as the old
default (11.8%, 0.59, −42%), with 18% less turnover and no borrowing. It still lags SPY (15.0% a year, 14.3% in
2021–2025). The research and its numbers are in `research.ipynb` (the index) and `research_01` to `research_04`.

## How it makes money

It buys stocks the model ranks in the top 1% for the next 21 trading days, holds each at least as long as that forecast,
and sells it once it falls out of the top 10%.

## Results

```bash
uv run ql backtest ensemble_21d_v2      # statistics here, the full report in report.html
```
