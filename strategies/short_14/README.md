# Short 14 Days (`short_14`)

Author: Ligang Yan

**Conclusion**: (Put this at the top: did it work? Give two or three key numbers: annual return, Sharpe ratio,
max drawdown, excess return over SPY. Write it even if it did not work.)

## How it makes money

(One sentence: how does this strategy make money?)

## How it works

(What each of the four steps does: which signal and data the alpha uses, how portfolio construction sizes positions,
what risk management limits, how execution places orders. If you use your own data, say which table in `data/mine/`,
where it comes from, and how its `known_date` is set.)

## Results

```bash
uv run ql backtest short_14 --start 2015-01-01
```

(Every backtest is registered automatically and shows up on this strategy's page in the console. Write your reading
of the results here: which periods made money, which lost, and why.)
