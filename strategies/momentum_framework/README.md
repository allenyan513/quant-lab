# Momentum top 20 (framework example) (`momentum_framework`)

Author: Allen

**Conclusion**: This is an example of how to write a strategy (it is what `ql new` generates, give or take comments), not a good
strategy: the idea is the same as `momentum_top20`, and the results are just as weak.

## How it makes money

The same idea as momentum_top20, written in QC's four-step framework so each component can be swapped on its own.

## How it works

Each insight says why it was issued, in its `tag`, which the engine writes to the run's `insights/<date>.json`:
`"momentum_12_1 rank 3/480, score 0.4123: in top 20"` for a stock picked, `"...: out of top 20"` for one sold because it dropped out
(or `"momentum_12_1: no score this month, out of top 20"`). This explains the signal only: risk management (the weight cap, the 25%
stop) and execution can still change the order that follows (each fill's `tag` in `trades.csv` says which step placed it, e.g.
`"risk: down 25% from its peak"`).

(What each of the four steps does: which signal and data the alpha uses, how portfolio construction sizes positions,
what risk management limits, how execution places orders. If you use your own data, say which table in `data/mine/`,
where it comes from, and how its `known_date` is set.)

## Results

```bash
uv run ql backtest momentum_framework
```

(Every backtest is registered automatically and shows up on this strategy's page in the console. Write your reading
of the results here: which periods made money, which lost, and why.)
