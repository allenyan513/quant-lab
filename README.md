# QuantLab

QuantLab is a quant trading research platform. Download 20 years of US stock data to your laptop, research it there,
write a trading strategy in QuantConnect's style and backtest it; paper trading and live trading are planned.

## Tutorial

The whole loop, in the order you will use it:

```
1 set up
2 dashboard
3 research (optional)
4 write a strategy
5 backtest
6 paper trading
7 live trading
```

### 1. Set up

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
address with a 6-digit code). Then sign in. On your laptop everyone is a read-only member.

What to look at first:

- **Strategies** (left nav): one entry per folder in `strategies/`. Your local site lists your working copy, so a strategy
  you create shows up here at once; the online site lists `main`'s.
- **A strategy's page** has five tabs: **Code** (the strategy's files, read-only), **Backtests** (every run, who ran it, filters;
  tick several to overlay their equity curves), **Paper trade** and **Live trade** (not built yet), **Outputs** (the daily result files, if outputs are on).
- **Data**, **Features** and **Daily runs**: what data the platform has, the inputs every strategy can read (`algorithm.features`,
  code in `quantlab/features/`; their values are the `features` table) with each one's coverage and latest study (**All studies** lists
  every registered study), and how the daily pipeline went.
- Your account, password and sign out are in the menu at the bottom of the left nav.

Good strategies to read first: `momentum_top20` (the simplest: one scheduled rebalance), `momentum_framework` (the same idea in the four-step framework).

### 3. Research in a notebook (optional)

Test an idea before writing a strategy: does this feature predict returns at all? Notebooks live in
`research/<topic>/<n>_<name>.ipynb`; open one in VS Code (or Cursor) and pick the project's `.venv` kernel, which `uv sync` installs.

```python
from AlgorithmImports import *

qb = QuantBook()                                    # the same calls as in a strategy
spy = qb.add_equity("SPY").symbol
qb.history(spy, 252, Resolution.DAILY)
```

Your own data (news, other APIs, your own features) goes in `data/mine/`: the program never touches it and it's not in git.
A full research guide (reading data, scoring an idea, the feature library, your own data) will come as a separate manual;
until then see [research/README.md](research/README.md) and `.claude/rules/research.md`.

### 4. Write a strategy

```bash
uv run ql new rsi_dip --description "Large caps in an uptrend that dipped hardest this week"
```

The name (`rsi_dip`: lowercase letters, digits and underscores) is the strategy's name everywhere. This generates
`strategies/rsi_dip/` with `main.py` (a working momentum skeleton), `config.json` (author from your `git config`,
description, parameters; `outputs`, `paper_trade` and `live_trade` say how the platform runs it) and `README.md`, and prints the strategy's link on your local dashboard (open while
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

And set its parameters in `config.json`: `"parameters": {"pool": "500", "top": "20", "every": "5"}` (override any of them
for one run with `--param top=30`). Piece by piece:

| Piece | In the example | What you can choose |
|---|---|---|
| Time window | `set_start_date`, `set_end_date` (in code only) | Any range the data covers. Features on the daily grid (`grid="D"`) are what the live `short_7d` backtests on from 2020; for longer histories use the monthly grid (`grid="M"`) and rebalance monthly, like `momentum_framework` |
| Bars and interval | `Resolution.DAILY`; `every=5` | Daily bars only. The framework runs once a day after the close; orders fill at the next open. Rebalance every n trading days with `TopRankPortfolioConstructionModel(top, every)`, or emit insights only on some days in your alpha (`momentum_framework` does it monthly) |
| Stock pool ("index") | the 500 largest by `log_cap` | There is no index-membership data (no historical S&P 500 lists). `features()` already returns the platform's pool: the top 3,000 US common stocks by market cap with at least $1M daily turnover, decided point-in-time. Narrow it by size or any other feature, as in the example |
| Indicator / signal | `rsi_14`, `ma_200` from the feature library | Any feature column (definitions: `quantlab/features/`), your own table (`self.mine(...)`), or prices (`self.history(...)`). QC's indicator helpers (`self.rsi(...)`, `self.sma(...)`) are not implemented yet and raise `NotSupported`: use the feature columns or compute from `history` |
| Portfolio | `TopRankPortfolioConstructionModel`: the `top` highest-`magnitude` insights, equal weight | `EqualWeightingPortfolioConstructionModel`, `InsightWeightingPortfolioConstructionModel`, `ConfidenceWeightingPortfolioConstructionModel`, or subclass `PortfolioConstructionModel` |
| Risk | max 10% per stock; sell a stock down 15% from cost | `MaximumDrawdownPercentPortfolio` (sell everything on a portfolio drawdown), `MaximumUnrealizedProfitPercentPerSecurity` (take profit), or subclass `RiskManagementModel` |
| Orders | `ImmediateExecutionModel`: market orders | Market orders fill at the next open with the engine's fees and slippage (`quantlab/engine/brokerage.py`). Limit and stop orders are not implemented yet |

Not using the framework is fine too: `momentum_top20` does it with one `self.schedule.on(...)` and `self.set_holdings(...)`.
Everything you read inside a strategy is point-in-time: you only ever see data known at that moment, so you can't
peek into the future by accident. All components: `quantlab/engine/framework.py`.

### 5. Run a backtest

```bash
uv run ql backtest rsi_dip                                  # over the dates in main.py; --param top=30, --evaluate 12 (score the insights with the ruler)
```

It prints the run id, the run directory, the run's link on your local dashboard and the statistics:

```
✓ Backtest completed  20261130T133546-658bba

  Total Return               …
  Annual Return              …
  Sharpe Ratio               …
  Max Drawdown               …
  Fills                      …
  Fees                       …
  Benchmark Return           …
  Excess Annual Return       …
  …

  Folder     data/runs/20261130T133546-658bba/
  Dashboard  http://localhost:5173/dashboard/strategy/rsi_dip/backtests/20261130T133546-658bba
             (needs ./scripts/dev.sh running)
```

The run directory has the details: `equity.csv`, `trades.csv`, `insights/<date>.json` (what your alpha said each day),
`log.txt` (your `self.log` / `self.debug` lines) and `charts/`.

Every run also records itself in the shared database (with your git email) and uploads its run directory, so it shows on the
dashboard: open the **Dashboard** link it printed (or the strategy's **Backtests** tab) for the KPIs, equity curve, orders and log.
Tick several runs to overlay their equity curves. A run of code that differs from the site's copy of the strategy (another
branch, unmerged changes) is flagged **Other code**; so is a run on a modified engine (fill rules or statistics:
`quantlab/engine/brokerage.py`, `statistics.py`). That doesn't block you; it just tells everyone the run isn't comparable with the others.
Online, a strategy's backtests show once the strategy is on `main`.

### 6. Paper trading (planned)

Not built yet. The idea: once your strategy is on `main`, switch it on and the cloud runs it forward every trading day
with simulated fills, on the same fill rules as backtests (`quantlab/engine/brokerage.py`). You watch how it trades on
new days without risking money.

### 7. Live trading (planned)

Not built yet. The idea: a strategy that holds up in paper trading runs unchanged against a real broker account.

## Submit your work

- Just talk to your Claude; it reads [CLAUDE.md](CLAUDE.md) first.
- Work on a branch from `dev` (`feature/<topic>`), run `uv run ruff check && uv run pytest` (CI doesn't run on PRs into `dev`),
  and open the PR against `dev` (`gh pr create --base dev`). The description starts with "Risk": what changed, what it affects, how you checked it.
  **Never push to `dev` or `main` directly.**
- Allen reviews and merges. Once it reaches `main`, the strategy and its backtests show on the online dashboard.
- Strategies live in `strategies/<name>/`. Big changes to the core in `quantlab/` (engine, data) start with an issue.
