# `long_short_momentum`

Author: Ligang Yan. An example of a strategy that sells short; the walk-through is [tutorial 6](../../docs/tutorials/6-long-short.md).

**Conclusion**: the short side lost money overall but halved how much the strategy follows the market. Long-short made 18.3%
a year against 16.7% for the same picks held long only and 12.9% for SPY, with a beta of 0.68 against 1.32 long only. The shorts
lost $0.52M over the twelve years; the lead comes from 2022, when they made 53% of the equity while the longs fell, and from the
longs compounding on that bigger account afterwards (plus about 1 point a year of interest on the cash the shorts brought in).
Its worst fall was −49%, against −47% long only and −34% for SPY (January 2015 to December 17, 2026, after fees, borrow fees,
the dividends the shorts paid and interest on cash).

## How it makes money

On the first trading day of each month it ranks the 500 largest stocks by **12-1 month momentum**: the return over the last
12 months, leaving out the latest month. It buys the 20 strongest for 100% of the equity and sells short the 20 weakest for
50%, each stock at an equal share. Winners tend to keep winning for a while and losers to keep losing, so the long side
should beat the market and the short side should fall with it.

It needs a margin account: a cash account cannot sell short. The shorts pay a borrow fee (0.5% a year by default) and every
dividend their stocks pay, and the account must stay above its maintenance margin or a margin call sells at the next open.
`on_margin_call` and `on_margin_call_warning` only log here.

## Results

```bash
uv run ql backtest long_short_momentum                          # the strategy: long 100%, short 50%
uv run ql backtest long_short_momentum --param short_weight=0   # the same picks, long only
uv run ql backtest long_short_momentum --param short_weight=1   # market neutral: long 100%, short 100%
```

| | Long-short | Long only | SPY |
|---|---|---|---|
| Annual return | 18.3% | 16.7% | 12.9% |
| Annual volatility | 33.5% | 34.6% | |
| Sharpe | 0.67 | 0.62 | |
| Worst fall | −49.2% (Jun–Nov 2026) | −46.7% (Jun–Nov 2026) | −33.7% (Feb–Mar 2020) |
| Average long / short / gross exposure | 100% / 50% / 149% | 100% / 0 / 100% | |
| Fees / borrow fees / dividends | $47,703 / $71,472 / −$98,520 | $20,124 / 0 / +$159,849 | |
| Interest earned / paid | $387,890 / 0 | $2,540 / $295 | |
| Margin calls | 0 | 0 | |
| Beta / alpha (annual) | 0.68 / 12.4% | 1.32 / 4.1% | |
| Profit: long / short / interest | $6.54M / −$0.52M / $0.39M | $5.30M (long only) | |

By year, the short side paid in the years the market fell or the weakest stocks kept falling, and cost money when they rebounded
(the "Short side" row is its profit as a share of the year's starting equity, from `short_pnl` in `equity.csv`):

| Year | 2015 | 2016 | 2017 | 2018 | 2019 | 2020 | 2021 | 2022 | 2023 | 2024 | 2025 | 2026 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Long-short | +13% | −19% | +13% | +6% | +14% | +44% | −16% | +49% | +8% | +72% | +26% | +41% |
| Long only | −4% | −8% | +22% | −8% | +32% | +59% | −9% | −7% | +15% | +66% | +32% | +43% |
| SPY | | +12% | +22% | −5% | +31% | +18% | +29% | −18% | +26% | +25% | +18% | +6% |
| Short side | +17% | −12% | −9% | +15% | −18% | −19% | −9% | +53% | −11% | 0% | −9% | −4% |

## What to keep in mind

- **Twenty stocks a side is a concentrated bet.** Volatility is about 34% a year, two and a half times SPY's, and both
  versions lost about half their value from June to November 2026.
- **The shorts cost about 1.4% of equity a year** in borrow fees and dividends paid, and the cash they bring in earns the
  1-month Treasury yield less 0.5% (nothing in 2015, 2016 and 2021, about 4.7% in 2023–2024). QuantLab has no borrow-rate data, so every
  stock pays 0.5% a year: the weakest stocks are often hard to borrow and cost far more, and a broker can refuse or recall
  a borrow. Try `self.set_security_initializer(lambda s: s.set_borrow_rate(0.05))` to see how much that matters.
- **Turnover is about 12x a year.** The fees here are IBKR's per-share fees with 5 bps of slippage; a larger account would
  move the price of the smaller names more.
- The first run of this strategy found two problems, now fixed in the engine: FMP has WHLR paying a $340 dividend on an
  $11 stock, which a short paid in full, and a margin call could not buy back a whole short. A single bad row can wreck a
  short book, so read the log (`Dividend: … not paid`, `Margin call …`) after every run.
