# Write and backtest your first strategy

You will create a strategy that buys large companies in an uptrend that dipped hardest this week, backtest it from 2020, and open its report in your browser.

> [!TIP]
> **You get:** a folder `strategies/rsi_dip/`, one backtest with its statistics in your terminal, and the same run on one page, `report.html`, with its equity curve.
>
> **You need:** [tutorial 1](1-setup.md) done: the data pulled.

## 1. Create the strategy folder

```bash
uv run ql new rsi_dip --description "Large caps in an uptrend that dipped hardest this week"
```

> [!TIP]
> `uv run ql new` with no name asks instead, one question at a time: the name, the author, the description. Each answer is checked before
> the next question, and nothing is written until you confirm.

The name (`rsi_dip`) is lowercase letters, digits and underscores, and starts with a letter. It becomes the strategy's name everywhere: the folder, its backtests, its result files. The command writes four files and prints the folder:

| File | What it is |
|---|---|
| `main.py` | The algorithm. It starts as a complete strategy, 70% SPY and 30% IEF rebalanced every six months; in step 3 you replace it |
| `research.ipynb` | An empty notebook for trying ideas (start it with `qb = ResearchBook()`). `uv run ql research rsi_dip` runs it; this tutorial doesn't need it |
| `config.json` | Author (from your `git config`), the description, default parameters, and whether the platform runs it daily |
| `README.md` | Your notes on the idea and its results |

`uv run ql list` lists the folders in your working copy, so `rsi_dip` shows there right away. The daily pipeline runs `main`'s folders, so it sees it once your pull request is merged.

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
from quantlab.strategy import *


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


class RsiDip(Algorithm):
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
> `algorithm.features(...)` returns only values known at the strategy's "now", so you can't use tomorrow's RSI by accident. `ma_200 > 0` means "price above its 200-day average": the feature is the price's distance from the average. All features and their definitions: `uv run ql admin features list`, and `quantlab/features/`.

### What you can change

| Piece | In the example | Your options |
|---|---|---|
| Time window | `set_start_date` (and `set_end_date`), in code only | Any range the data covers. The daily feature grid (`grid="D"`) only goes back as far as it was backfilled (`ql data info` shows the features table's dates; on the fake test data, only from 2024-11-18). For longer histories use the monthly grid (`grid="M"`) and rebalance monthly, like `strategies/momentum_framework` |
| Stock pool | the 500 largest by `log_cap` | `features()` already returns the platform's pool: the top 3,000 US common stocks by market cap with at least $1M daily turnover, decided point in time. There is no index-membership data (no historical S&P 500 lists) |
| Signal | `rsi_14`, `ma_200` | Any feature column, your own table (`self.mine(...)`), or prices (`self.history(...)`) |
| Portfolio | `TopRankPortfolioConstructionModel(top, every)`: the `top` highest-magnitude insights, equal weight, every `every` trading days | `EqualWeightingPortfolioConstructionModel`, `InsightWeightingPortfolioConstructionModel`, `ConfidenceWeightingPortfolioConstructionModel` (each takes `rebalance=timedelta(days=7)` to also rebalance on a timetable), or your own subclass |
| Risk | at most 10% per stock; sell a stock 15% below its cost | `MaximumDrawdownPercentPortfolio`, `MaximumUnrealizedProfitPercentPerSecurity`, `TrailingStopRiskManagementModel` (sell 15% below the peak since bought), `MaximumSectorExposureRiskManagementModel` (no sector above 20%), or your own subclass |
| Orders | `ImmediateExecutionModel`: market orders | Market orders only, filled at the next open with fees and slippage. Limit and stop orders are not built yet. `self.settings.minimum_order_margin_portfolio_percentage = 0.01` skips orders worth less than 1% of the equity |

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

  Folder  data/runs/20261130T133546-658bba/
  Report  data/runs/20261130T133546-658bba/report.html
          (open it in a browser: no server needed)
```

`report.html` is the whole run on one page: full-run headline numbers, growth of $10,000 against your benchmark,
drawdowns labeled in percent, calendar-year return bars and values, cash exposure when available, every statistic, the positions at the end and the
last fills. Metric explanations distinguish total from annualized return and explain risk and costs.

It opens in any browser, offline, with no external assets. Hover over a chart (or focus it and use the arrow keys) to
inspect dates. **Latest year** zooms the growth and drawdown charts; growth is rebased from the previous year-end when
available, while drawdown retains the peak since the run began. The headline numbers and yearly return bars still
cover the full run, and the first or last calendar year may be partial. The latest year is not automatically a held-out
test period. Without JavaScript, full-run charts and tables still show. **Print / save as PDF** prints the current view.

New backtests generate this layout automatically after updating QuantLab. Existing HTML files stay as they were unless
regenerated with `quantlab.engine.report.write(run_dir)`; regenerating the HTML reads saved outputs and does not rerun
the strategy or change its numbers. Paper reports use the same layout. If `--evaluate` saved a ruler evaluation, its base-rate edge, t-statistic, coverage
and verdict appear separately from trading returns.

The run folder holds the details:

| File | What it holds |
|---|---|
| `equity.csv` | The portfolio's value every day |
| `trades.csv` | Every fill: price, shares, fee |
| `positions.json` | What it held at the end |
| `insights/<date>.json` | What your alpha said each day |
| `log.txt` | Your `self.log` and `self.debug` lines, and the engine's |
| `report.html` | All of the above on one page, for a browser |
| `charts/` | Your `self.plot` series |

## 5. Find your past runs

Every run stays in `data/runs/` on your laptop, each with its `report.html`. `uv run ql list` shows each strategy's last
backtest; the runs one by one:

```bash
uv run ql admin backtest list rsi_dip        # this strategy's backtests, newest first, with annual return and Sharpe
uv run ql admin backtest show <run_id>       # one of them: window, parameters, every statistic, its folder
```

Nothing is uploaded: to show a run to someone, send its `report.html`.

## 6. Trade it live, on simulated money

When a backtest looks right, let it trade forward on simulated money, one day at a time, from today on:

```bash
uv run ql live start rsi_dip
```

It needs [Docker Desktop](https://docs.docker.com/get-docker/) open: a node runs in a Docker container (the first start builds
its image, which takes a few minutes). The **node** is a process that keeps your strategy in memory. It trades what is due
now (the first time: it opens an account with the strategy's `set_cash` and places the first orders), then wakes every
10 minutes and, once a new day's data is there, trades that day. Orders placed after a close fill at the next open, as in a backtest. Days already
traded are never changed, so unlike a backtest this result can't be tuned after the fact.

```bash
uv run ql live list             # every node: running, stopped, failed or crashed, and its account
uv run ql live logs rsi_dip     # what the node did, tick by tick
uv run ql live stop rsi_dip     # stop it; the account stays, and start carries it on
```

```text
NAME     BROKER  NODE     SINCE       LAST DAY    EQUITY      RETURN  SPY     LAST TICK  API    NEXT OPEN
rsi_dip  sim     running  2026-12-03  2026-12-05  $1,004,120  0.41%   0.12%   done       :8701  -
```

The account and the node's files are in `data/live/rsi_dip/sim/`, with a `report.html` updated after every new day.

- **The laptop slept or was off:** the next tick trades every day it missed, in order.
- **You changed `main.py`:** from the next day the node trades the new code, as a new segment of the same account (cash and
  positions carry on; what the old code kept in memory does not).
- **The node shows `failed`:** the strategy raised an error, so the node stopped. `uv run ql live logs rsi_dip` shows it;
  fix it, then `uv run ql live start rsi_dip`.
- **The laptop restarted:** the node comes back by itself when Docker Desktop is open again (set Docker Desktop to start
  when you log in), and carries the same account on. Until then it shows `stopped` or `crashed`; `ql doctor` says so too.

How an account works: [Live trading](../how-it-works/11-live-trading.md). The same node can trade an IBKR paper account
through IB Gateway, with `ql live start rsi_dip --broker ibkr`: [The IBKR broker](../how-it-works/13-ibkr.md).

## If something goes wrong

- **`NotSupported` on `self.rsi(...)` or `self.sma(...)`**: Indicator helpers are not built. Use the feature columns, or compute from `self.history(...)`.
- **No trades at all**: print `len(f)` in your alpha with `algorithm.log(...)` and read `log.txt`. On days before the daily grid starts, `features(grid="D")` is empty; use `grid="M"`, or start later.
- **`ZeroDivisionError` in your own code**: a selection can come back empty on some days (a quiet data day, a small pool). Return early when it does.

## Going further: a model instead of rules

Instead of hand-written rules like `rsi_14 < 30`, a strategy can score stocks with a machine-learning model. `--template ml` makes a folder that does exactly that: make one and run it as it is.

```bash
uv run ql new ml_idea --template ml
uv run ql research ml_idea     # research.ipynb: train on 2010–2023, print the test numbers for 2024 on, save model.pkl
uv run ql backtest ml_idea     # main.py loads model.pkl (never retrains) and trades its top 20 from 2024
```

The notebook and `main.py` share the strategy's object store: the
notebook saves `model.pkl`, `main.py` reads it. The backtest starts where the test years start, so the model is never graded on
months it learned from. A model can also be retrained while the backtest runs, for example every January:
`strategies/short_7d_wf` is that example; how it works: [Training a model inside a backtest](../how-it-works/5-engine.md#training-a-model-inside-a-backtest).

## Next

[Study a feature](4-study-a-feature.md): check whether a signal like `rsi_14` predicts returns at all before you build a strategy on it.
