# Momentum top 20 (framework example) (`momentum_framework`)

Author: Allen

**Conclusion**: This is an example of how to write a strategy (it is exactly what `ql new` generates), not a good
strategy: the idea is the same as `momentum_top20`, and the results are just as weak.

## How it makes money

The same idea as momentum_top20, written in QC's four-step framework so each component can be swapped on its own.

## How it works

(What each of the four steps does: which signal and data the alpha uses, how portfolio construction sizes positions,
what risk management limits, how execution places orders. If you use your own data, say which table in `data/mine/`,
where it comes from, and how its `known_date` is set.)

## Results

```bash
uv run ql backtest momentum_framework --start 2015-01-01
```

(Every backtest is registered automatically and shows up on this strategy's page in the console. Write your reading
of the results here: which periods made money, which lost, and why.)
