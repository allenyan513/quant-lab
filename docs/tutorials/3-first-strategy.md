# Write and backtest your first strategy

You will create a strategy that buys large companies in an uptrend that dipped hardest this week, backtest it from 2020, and open the run on your dashboard.

> [!TIP]
> **You get:** a folder `strategies/rsi_dip/`, one backtest with its statistics in your terminal, and the same run with its equity curve on the dashboard.
>
> **You need:** [tutorial 1](1-setup.md) done: the data pulled and `./scripts/dev.sh` running in another terminal.

## 1. Create the strategy folder

```bash
uv run ql new rsi_dip --description "Large caps in an uptrend that dipped hardest this week"
```

> [!TIP]
> `uv run ql new` with no name asks instead, one question at a time: the name, the author, a template (`ml`, or a copy of
> any strategy already in `strategies/`), the description, the parameters and paper trading. Each answer is checked before
> the next question, and nothing is written until you confirm. This tutorial uses the `ml` template, the default.

The name (`rsi_dip`) is lowercase letters, digits and underscores, and starts with a letter. It becomes the strategy's name everywhere: the folder, the site, its backtests. The command writes four files and prints the strategy's link on your local dashboard:

| File | What it is |
|---|---|
| `main.py` | The algorithm. It starts as a strategy that trades with the model `research.ipynb` trains; in step 3 you replace it with rules |
| `research.ipynb` | A notebook (`qb = QuantBook()`, as on QuantConnect) that trains that model: load the data, split by time, train, test, save. `uv run ql research rsi_dip` runs it; this tutorial's rules don't need it ([the model path](#going-further-a-model-instead-of-rules)) |
| `config.json` | Author (from your `git config`), the description, default parameters, and whether the platform runs it daily |
| `README.md` | Your notes on the idea and its results |

Your local dashboard lists the folders in your working copy, so `rsi_dip` shows under **Strategies** right away. The online site lists `main`'s folders, so it appears there once your pull request is merged.

## 2. Know the four pieces

A strategy written in the framework is four pieces you can swap one at a time. Every trading day after the close they run in this order, and the orders they place fill at the next day's open.

```mermaid
flowchart LR
    A["Alpha<br/>scores stocks: Insight up,<br/>for how long, how strongly"] --> P["Portfolio<br/>insights → target weights"]
    P --> R["Risk<br/>trims targets:<br/>max weight, stop-loss"]
    R --> E["Execution<br/>targets → orders,<br/>filled at the next open"]
```

You write the **Alpha**. The other three are ready-made models you pick; all of them are in `quantlab/engine/framework.py`. How a day runs, in detail: [The engine](../how-it-works/5-engine.md).

## 3. Write main.py

Replace `strategies/rsi_dip/main.py` with this:

```python title="strategies/rsi_dip/main.py"
# region imports
from AlgorithmImports import *

# endregion


class RsiDipAlpha(AlphaModel):
    """Every trading day: among the `pool` largest stocks, the ones in an uptrend (price above its 200-day average)
    that dipped hardest (lowest 14-day RSI) score highest."""

    def __init__(self, pool: int = 500):
        self.pool = pool

    def update(self, algorithm, data):
        f = algorithm.features(names=["log_cap", "rsi_14", "ma_200"], grid="D")   # latest features known now
        if f.empty:
            return []
        big = f.nlargest(self.pool, "log_cap")                 # the "index": the largest companies
        picks = big[(big["ma_200"] > 0) & big["rsi_14"].notna()]
        return [Insight.price(s, timedelta(days=10), InsightDirection.UP, magnitude=100 - rsi)
                for s, rsi in picks["rsi_14"].items()]


class RsiDip(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2020, 1, 1)                        # backtest window: the only place it is set (no end = last day of data)
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.add_equity("SPY", Resolution.DAILY)               # daily bars only

        pool = self.get_parameter("pool", 500)
        top = self.get_parameter("top", 20)
        every = self.get_parameter("every", 5)                 # rebalance every 5 trading days = weekly
        self.set_alpha(RsiDipAlpha(pool))                                              # 1. alpha
        self.set_portfolio_construction(TopRankPortfolioConstructionModel(top, every)) # 2. portfolio
        self.add_risk_management(MaximumSecurityWeight(0.10))                         # 3. risk
        self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.15))
        self.set_execution(ImmediateExecutionModel())                                  # 4. execution
```

Then set its default parameters in `strategies/rsi_dip/config.json`, replacing the skeleton's:

```json title="strategies/rsi_dip/config.json"
"parameters": {"pool": "500", "top": "20", "every": "5"}
```

Parameters are strings in `config.json`; `get_parameter` turns them into the type of the default you pass it (`500` → an int).

> [!NOTE]
> `algorithm.features(...)` returns only values known at the strategy's "now", so you can't use tomorrow's RSI by accident. `ma_200 > 0` means "price above its 200-day average": the feature is the price's distance from the average. All features and their definitions are on the dashboard's **Features** page and in `quantlab/features/`.

### What you can change

| Piece | In the example | Your options |
|---|---|---|
| Time window | `set_start_date` (and `set_end_date`), in code only | Any range the data covers. The daily feature grid (`grid="D"`) only goes back as far as it was backfilled (`ql admin store info` shows the features table's dates; on the fake test data, only from 2024-11-18). For longer histories use the monthly grid (`grid="M"`) and rebalance monthly, like `strategies/momentum_framework` |
| Stock pool | the 500 largest by `log_cap` | `features()` already returns the platform's pool: the top 3,000 US common stocks by market cap with at least $1M daily turnover, decided point in time. There is no index-membership data (no historical S&P 500 lists) |
| Signal | `rsi_14`, `ma_200` | Any feature column, your own table (`self.mine(...)`), or prices (`self.history(...)`) |
| Portfolio | `TopRankPortfolioConstructionModel(top, every)`: the `top` highest-magnitude insights, equal weight, every `every` trading days | `EqualWeightingPortfolioConstructionModel`, `InsightWeightingPortfolioConstructionModel`, `ConfidenceWeightingPortfolioConstructionModel`, or your own subclass |
| Risk | at most 10% per stock; sell a stock 15% below its cost | `MaximumDrawdownPercentPortfolio`, `MaximumUnrealizedProfitPercentPerSecurity`, or your own subclass |
| Orders | `ImmediateExecutionModel`: market orders | Market orders only, filled at the next open with fees and slippage. Limit and stop orders are not built yet |

You don't have to use the framework: `strategies/momentum_top20` does the same kind of thing with one scheduled `rebalance` and `self.set_holdings(...)`.

## 4. Run the backtest

```bash
uv run ql backtest rsi_dip
```

Change a parameter for one run without editing `config.json`:

```bash
uv run ql backtest rsi_dip --param top=30
```

It prints the run id, the statistics and where to look next:

```text
✓ Backtest completed  20261130T133546-658bba

  Total Return               …
  Annual Return              …
  Sharpe Ratio               …
  Max Drawdown               …
  Fills                      …
  Fees                       …
  Benchmark Return           …
  Excess Annual Return       …

  Folder     data/runs/20261130T133546-658bba/
  Report     data/runs/20261130T133546-658bba/report.html
             (open it in a browser: no server needed)
  Dashboard  http://localhost:5173/dashboard/strategy/rsi_dip/backtests/20261130T133546-658bba
             (needs ./scripts/dev.sh running)
```

`report.html` is the whole run on one page: the headline numbers, equity against SPY, the drawdown, every statistic, the
positions at the end and the last fills. It opens in any browser, offline.

The run folder holds the details:

| File | What it holds |
|---|---|
| `equity.csv` | The portfolio's value every day |
| `trades.csv` | Every fill: price, shares, fee |
| `positions.json` | What it held at the end (the Positions tab) |
| `insights/<date>.json` | What your alpha said each day (the Insights tab) |
| `log.txt` | Your `self.log` and `self.debug` lines, and the engine's |
| `report.html` | All of the above on one page, for a browser |
| `charts/` | Your `self.plot` series |

## 5. See it on the dashboard

Open the **Dashboard** link it printed. Every run records itself in the shared database (with your git email) and uploads its folder, so the strategy's **Backtests** tab lists it for everyone: tick several runs to overlay their equity curves. The run's own page shows the statistics, the equity curve, the orders and the log.

> [!WARNING]
> A run of code that differs from the site's copy of the strategy (another branch, unmerged changes) is flagged **Other code**; so is a run on a changed engine (fill rules or statistics). It still shows, it just isn't comparable with the others. Why: [Strategies are folders](../how-it-works/6-strategies.md).

The same records from the terminal:

```bash
uv run ql admin backtest list rsi_dip        # this strategy's backtests, newest first, with annual return and Sharpe
uv run ql admin backtest show <run_id>       # one of them: window, parameters, every statistic, its folder
```

## 6. Paper trade it

When a backtest looks right, let it run forward every night on simulated money:

```bash
uv run ql admin paper enable rsi_dip
```

This sets `"paper_trade": {"enabled": true}` in its `config.json`. Commit it and open a pull request into `dev`; once Allen releases it to `main`, the nightly pipeline opens its account, and `uv run ql admin paper list` (or the strategy's **Paper trade** tab) follows it. How it works: [Paper trading](../how-it-works/11-paper-trading.md).

## If something goes wrong

- **`NotSupported` on `self.rsi(...)` or `self.sma(...)`**: QuantConnect's indicator helpers are not built. Use the feature columns, or compute from `self.history(...)`.
- **No trades at all**: print `len(f)` in your alpha with `algorithm.log(...)` and read `log.txt`. On days before the daily grid starts, `features(grid="D")` is empty; use `grid="M"`, or start later.
- **`ZeroDivisionError` in your own code**: a selection can come back empty on some days (a quiet data day, a small pool). Return early when it does.

## Going further: a model instead of rules

Instead of hand-written rules like `rsi_14 < 30`, a strategy can score stocks with a machine-learning model. The folder `ql new` makes does exactly that before you replace `main.py`: make a second one and run it as it is.

```bash
uv run ql new ml_idea
uv run ql research ml_idea     # research.ipynb: train on 2010–2023, print the test numbers for 2024 on, save model.pkl
uv run ql backtest ml_idea     # main.py loads model.pkl (never retrains) and trades its top 20 from 2024
```

The notebook and `main.py` share the strategy's object store, as a QuantConnect project's research and algorithm do: the
notebook saves `model.pkl`, `main.py` reads it. The backtest starts where the test years start, so the model is never graded on
months it learned from. A model can also be retrained while the backtest runs, for example every January:
`strategies/short_7d_wf` is that example; how it works: [Training a model inside a backtest](../how-it-works/5-engine.md#training-a-model-inside-a-backtest).

## Next

[Study a feature](4-study-a-feature.md): check whether a signal like `rsi_14` predicts returns at all before you build a strategy on it.
