# quant-lab

Our own quant research platform: FMP data only, strategies written the QuantConnect way (same API and classes as
QC's open-source LEAN engine), backtests run on your laptop. Its one output to the outside world is a daily result
file per live strategy (today: `long_12m` and `short_7d`), served read-only at `/files/results/` where outside systems read it.

- Where to start: the tutorial below, then [CLAUDE.md](CLAUDE.md) (rules, layout, how to run) and `.claude/rules/` (per-directory rules).
- The repo is code-first: no separate design docs. Early design docs are archived as closed issues labelled "文档存档".
- Research: [research/README.md](research/README.md).

This repo is also a team project for a machine-learning course. You can do two things here:

1. **Write trading strategies**: bring your own ideas, research and data, and build them into the four steps of a
   quant strategy (alpha, portfolio construction, risk management, execution).
2. **Co-maintain the core engine**: the backtest engine is written from scratch in QuantConnect's style
   (`quantlab/engine/`). If something is wrong or missing, send code.

## Tutorial: from zero to your first backtest

The whole loop, in the order you will use it:

```
1 set up  ->  2 open the dashboard  ->  3 research (optional)  ->  4 write a strategy  ->  5 backtest  ->  6 submit
```

### 1. Set up (about 30 minutes, mostly the download)

```bash
git clone git@github.com:allenyan513/quant-lab.git && cd quant-lab
uv sync                      # install dependencies (Python and the notebook kernel)
uv run ql data pull          # download the data to data/ (about 4 GB, a few minutes)
```

Nothing to configure: `.env.dev` in the repo already has the data endpoint and the database account. Data is read-only
and the database account can only read, and write research and backtest records, so nothing you do locally can touch
the production data or the website. Run `uv run ql data pull` again whenever you want the latest data.

### 2. Open the dashboard

```bash
./scripts/dev.sh             # starts the local site; leave it running in its own terminal
```

Open http://localhost:5173/ and click **Create account** (Google, or email and password; an email account confirms its
address with a 6-digit code). Then sign in. The same account works on the online dashboard,
https://lab.sweetvaluelab.com/dashboard. On your laptop everyone is a read-only member.

What to look at first:

- **Strategies** (left nav): one entry per folder in `strategies/`. Your local site lists your working copy, so a strategy
  you create shows up here at once; the online site lists `main`'s.
- **A strategy's page** has four tabs: **Overview** (latest backtest, equity curves, recent runs), **Code** (the strategy's
  files, read-only), **Backtests** (every run, who ran it, filters; tick several and **Compare**), **Daily results** (live strategies only).
- **Factors**: the factor library every strategy can use, with each factor's latest score, and every registered study.
- **Data** and **Daily runs**: what data the platform has and how the daily pipeline went.

Good strategies to read first: `momentum_top20` (the simplest: one scheduled rebalance), `momentum_framework` (the same idea in the four-step framework).

### 3. Research in a notebook (optional)

Before writing a strategy you may want to test an idea: does this factor predict returns at all? Notebooks live in
`research/<topic>/<n>_<name>.ipynb`; open one in VS Code (or Cursor) and pick the project's `.venv` kernel, which `uv sync` installs.
Read [research/README.md](research/README.md) for the studies so far and what they found.

**Read data.** Three ways, all from the same data directory:

```python
from AlgorithmImports import *
from quantlab.research.read import read
from quantlab.research.panel import load_panel

f = read("features", columns=["sid", "date", "rsi_14", "momentum_12_1"], first="2020-01-01")   # any table, straight

qb = QuantBook()                                    # the QuantConnect way, same calls as in a strategy
spy = qb.add_equity("SPY").symbol
qb.history(spy, 252, Resolution.DAILY)
qb.set_start_date(2021, 6, 30)                      # move "now": history stops at this day
```

`load_panel` (below) gives one row per stock and rating date with the factors **and the answers** (the return over the next
months, compared with SPY).

**Measure a score with the ruler.** Don't invent your own metrics: `quantlab.research.grading` sorts the stocks by your
score into grades S (top 10%), A, B, C, D on each date and measures how often grade S beats SPY compared with all stocks.
A score passes when that main metric is above 0 with t ≥ 2.

```python
from datetime import date
from quantlab.research import experiments
from quantlab.research.grading import evaluate, summarise

with experiments.study("single_factor", params={"factor": "momentum_12_1", "horizon": 3}, register=False) as run:
    d = load_panel(run.store, horizons=(3,), first=date(2020, 1, 1))
    numbers, checks = summarise(evaluate(d, d["momentum_12_1"], horizon=3))
```

`register=False` keeps a trial run on your laptop. Once the parameters are settled, run it once with registration on: it then
shows on the dashboard under **Factors**. Name studies with a prefix by direction (`single_factor`, `short_`, `ml_lgbm_` …).

**Shortcuts from the command line:**

```bash
uv run ql study factor momentum_12_1 --horizon 12     # the ruler on one factor
uv run ql study baseline --horizon 12                 # what random scores get (the noise level)
uv run ql lab ablate --add rsi_14                     # does adding a column improve the reference ML model?
uv run ql study list                                  # registered studies
```

**The factor library** (columns of the `features` table, computed daily for about 3,000 US stocks):
fundamentals `roic`, `earnings_yield`, `profit_stability`, `gross_profitability`, `sue`;
price `momentum_12_1`, `reversal_1m`, `low_volatility`, `high_52w`, `range_20d`, `ret_1d|3d|5d|10d|63d`, `vol_20d`, `vol_60d`;
technical `rsi_14`, `rsi_5`, `ma_20`, `ma_50`, `ma_200` (distance from the moving average);
volume `volume_1d`, `volume_5d`, `down_volume_10d`; size `log_cap`. Definitions: `quantlab/factors/`.

**Your own data goes in `data/mine/`.** Everything else under `data/` is managed by the program; `data/mine/` is yours
(news, social media, data from other APIs, your own factors). The program never touches it and it's not in git.

```python
import pandas as pd
from quantlab.core import settings
from quantlab.data import mine

df = pd.DataFrame({"sid": [...], "date": [...], "known_date": [...], "score": [...]})   # conventions: quantlab/data/mine.py
mine.save("news_sentiment", df, settings.load().data_root)
```

`known_date` is "the day this row became known". Get it right and backtests can't peek into the future. To read it:
`self.mine("news_sentiment")` in a strategy, `DataPortal(store).mine("news_sentiment")` in research. `uv run ql data mine` lists your tables.

Two rules: **the part that computes factors and trains models may use only data known at the time** (research may look
at the future only to compute the answers); and **put the conclusion in the first cell** and commit the notebook with its outputs,
failures included. More: `.claude/rules/research.md`.

### 4. Write a strategy

```bash
uv run ql new rsi_dip "RSI dip" --description "Large caps in an uptrend that dipped hardest this week"
```

This generates `strategies/rsi_dip/` with `main.py` (a working momentum skeleton), `config.json` (title, author from your
`git config`, description, parameters) and `README.md`, and prints the strategy's link on your local dashboard (open while
`./scripts/dev.sh` runs). Now replace `main.py`
with your idea. The example below fills in every piece of a basic strategy:

```python
# region imports
from AlgorithmImports import *

# endregion


class RsiDipAlpha(AlphaModel):
    """Every trading day: among the `pool` largest stocks, the ones in an uptrend (price above its 200-day average)
    that dipped hardest (lowest 14-day RSI) score highest."""

    def __init__(self, pool: int = 500):
        self.pool = pool

    def update(self, algorithm, data):
        f = algorithm.features(names=["log_cap", "rsi_14", "ma_200"], grid="D")   # latest factors known now
        if f.empty:
            return []
        big = f.nlargest(self.pool, "log_cap")                 # the "index": the largest companies
        picks = big[(big["ma_200"] > 0) & big["rsi_14"].notna()]
        return [Insight.price(s, timedelta(days=10), InsightDirection.UP, magnitude=100 - rsi)
                for s, rsi in picks["rsi_14"].items()]


class RsiDip(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2020, 1, 1)                        # backtest window (override with --start / --end)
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

And set its parameters in `config.json`: `"parameters": {"pool": "500", "top": "20", "every": "5"}` (override any of them
for one run with `--param top=30`). Piece by piece:

| Piece | In the example | What you can choose |
|---|---|---|
| Time window | `set_start_date`, `--start` / `--end` | Any range the data covers. Factors on the daily grid (`grid="D"`) are what the live `short_7d` backtests on from 2020; for longer histories use the monthly grid (`grid="M"`) and rebalance monthly, like `momentum_framework` |
| Bars and interval | `Resolution.DAILY`; `every=5` | Daily bars only. The framework runs once a day after the close; orders fill at the next open. Rebalance every n trading days with `TopRankPortfolioConstructionModel(top, every)`, or emit insights only on some days in your alpha (`momentum_framework` does it monthly) |
| Stock pool ("index") | the 500 largest by `log_cap` | There is no index-membership data (no historical S&P 500 lists). `features()` already returns the platform's pool: the top 3,000 US common stocks by market cap with at least $1M daily turnover, decided point-in-time. Narrow it by size or any other factor, as in the example |
| Indicator / signal | `rsi_14`, `ma_200` from the factor library | Any factor column (list in step 3), your own table (`self.mine(...)`), or prices (`self.history(...)`). QC's indicator helpers (`self.rsi(...)`, `self.sma(...)`) are not implemented yet and raise `NotSupported`: use the factor columns or compute from `history` |
| Portfolio | `TopRankPortfolioConstructionModel`: the `top` highest-`magnitude` insights, equal weight | `EqualWeightingPortfolioConstructionModel`, `InsightWeightingPortfolioConstructionModel`, `ConfidenceWeightingPortfolioConstructionModel`, or subclass `PortfolioConstructionModel` |
| Risk | max 10% per stock; sell a stock down 15% from cost | `MaximumDrawdownPercentPortfolio` (sell everything on a portfolio drawdown), `MaximumUnrealizedProfitPercentPerSecurity` (take profit), or subclass `RiskManagementModel` |
| Orders | `ImmediateExecutionModel`: market orders | Market orders fill at the next open with the engine's fees and slippage (`quantlab/engine/brokerage.py`). Limit and stop orders are not implemented yet |

Not using the framework is fine too: `momentum_top20` does it with one `self.schedule.on(...)` and `self.set_holdings(...)`.
Everything you read inside a strategy is point-in-time: you only ever see data known at that moment, so you can't
peek into the future by accident. All components: `quantlab/engine/framework.py`.

### 5. Run a backtest

```bash
uv run ql backtest rsi_dip --start 2020-01-01               # --end 2024-12-31, --param top=30, --evaluate 12 (score the insights with the ruler)
```

It prints the run id, the run directory and the statistics:

```
Run 20261130T133546-658bba: completed
Directory: data/runs/20261130T133546-658bba
  Total Return: …
  Annual Return: …
  Sharpe Ratio: …
  Max Drawdown: …
  Fills: …
  Fees: …
  Benchmark Return: …
  Excess Annual Return: …
  …
```

The run directory has the details: `equity.csv`, `trades.csv`, `insights/<date>.json` (what your alpha said each day),
`log.txt` (your `self.log` / `self.debug` lines) and `charts/`.

Every run also records itself in the shared database (with your git email) and uploads its run directory, so it shows on the
dashboard: open the strategy, tab **Backtests**, or go straight to
`http://localhost:5173/dashboard/strategy/rsi_dip/backtests/<run id>` for the KPIs, equity curve, orders and log.
Tick several runs and **Compare** to overlay them. A run of code that differs from the site's copy of the strategy (another
branch, unmerged changes) is flagged **Other code**; so is a run on a modified engine (fill rules or statistics:
`quantlab/engine/brokerage.py`, `statistics.py`). That doesn't block you; it just tells everyone the run isn't comparable with the others.
Online, a strategy's backtests show once the strategy is on `main`.

### 6. Submit your work

- Just talk to your Claude; it reads [CLAUDE.md](CLAUDE.md) first.
- Work on a branch from `dev` (`feature/<topic>`), run `uv run ruff check && uv run pytest` (CI doesn't run on PRs into `dev`),
  and open the PR against `dev` (`gh pr create --base dev`). The description starts with "Risk": what changed, what it affects, how you checked it.
  **Never push to `dev` or `main` directly.**
- Allen reviews and merges. Once it reaches `main`, the strategy and its backtests show on the online dashboard.
- Strategies live in `strategies/<name>/`. Big changes to the core in `quantlab/` (engine, data) start with an issue.

## Roadmap

- **Paper trading** (not built yet): run a strategy forward every day against simulated fills. The fill rules
  (`quantlab/engine/brokerage.py`) are already written to be shared by backtests and paper trading.
- **Live trading with a broker** (not built yet).
