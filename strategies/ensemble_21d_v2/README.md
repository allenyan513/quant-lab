# `ensemble_21d_v2`

Author: Ligang Yan. Copied from `strategies/ensemble_21d/`: the same yearly model and daily scores; this copy researches
how the picks are held (portfolio construction and risk).

**Conclusion** (2020–2025, checked on 2012–2019, 2026 kept for the final check): the default since 2026-12-09 is
research_03's **H** with research_05's drawdown cut **R6**. It earns 13.4% a year (8.0% in 2021–2025), with a Sharpe
ratio of 0.87 and a max drawdown of −22.9% (H alone: 11.9%, 0.66, −38.6%; on 2012–2019: 13.3%, 1.11, −15.7% against
H's 13.7%, 1.11, −20.5%). R6 rests on only four triggers in 14 years. It still lags SPY (14.9% a year, 14.4% in
2021–2025). The research and its numbers are in `research.ipynb` (the index) and `research_01` to `research_05`.

## How it makes money

It buys stocks the model ranks in the top 1% for the next 21 trading days, holds each at least as long as that forecast,
and sells it once it falls out of the top 10%. If the whole portfolio falls 15% below its high, it sells everything and
waits 21 trading days before buying again.

## Results

```bash
uv run ql backtest ensemble_21d_v2      # statistics here, the full report in report.html
```
