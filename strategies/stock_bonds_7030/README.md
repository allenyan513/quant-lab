# `stock_bonds_7030`

Author: Ligang Yan. This folder is the template `ql new` copies: a change here changes every new strategy.

**Conclusion**: a calmer ride than SPY for a lower return: 8.6% a year against SPY's 10.6%, worst fall -36%
(January 2008 to December 10, 2026, after fees).

## How it makes money

It holds 70% US stocks (SPY) and 30% US Treasury bonds of 7 to 10 years (IEF). The bonds often hold up when stocks fall.
On the first trading day of every January and July it sells what grew past its share and buys the other, back to 70/30.

## Results

```bash
uv run ql backtest stock_bonds_7030                     # statistics here, the full report in report.html
uv run ql backtest stock_bonds_7030 --param bonds=TLT   # other bonds: here Treasuries of 20 years and more
```
