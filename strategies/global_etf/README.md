# `global_etf`

Author: Ligang Yan

**Conclusion**: it does not beat SPY. From 2008 to December 10, 2026 it made **7.4% a year against 10.6%**, with a Sharpe ratio above the
risk-free rate of **0.50 against 0.54**. It falls less, **-40% against -52%**, but SPY with a third in short Treasuries falls less still and earns more.

## How it makes money

By holding four kinds of assets that do not always fall together, so that a bad year for one is softened by the others.

## How it works

| | US (70%) | Abroad (30%) |
|---|---|---|
| **Stocks (70%)** | SPY 49% | VEU 21% |
| **Bonds (30%)** | IEF 21% | EMB 9% |

On the first trading day of January and July it goes back to these weights. Dividends wait in cash until then. There is no signal and no model.

Why these (the work is in `research.ipynb`):

- **70/30, not 60/40**: 60/40 in stocks and bonds has a slightly higher Sharpe over the whole period (0.52 against 0.50), but earns less and did worse
  since 2022. Holding 60/40 at home and abroad is worse in every way.
- **Every 6 months**: how often hardly matters; this depends least on the month one starts in, without trading much.
- **IEF**: longer Treasuries won before 2022, shorter ones since. The middle one is the least wrong.
- **VEU and EMB**: VEU beat VWO in both periods. EMB is the one foreign bond ETF tested.

## Results

```bash
uv run ql backtest global_etf      # from 2008, about half a minute
```

| | Strategy | SPY |
|---|---|---|
| Return per year | 7.4% | 10.6% |
| Volatility | 13.4% | 19.8% |
| Sharpe, above the risk-free rate | 0.50 | 0.54 |
| Worst fall | -40% | -52% |

`ql backtest` prints a Sharpe of 0.60: it counts the risk-free rate as zero. Both rows above take it off.
The 30% in bonds costs about 2 points of return a year, the 30% abroad about 1.
