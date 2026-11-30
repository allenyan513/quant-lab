# quant-lab

Our own quant research platform: FMP data only, strategies written the QuantConnect way (same API and classes as
QC's open-source LEAN engine), backtests run on your laptop. Its one output to the outside world is a daily result
file per live strategy (today: `long_12m` and `short_7d`; sweetvaluelab.com reads them and does its own grading).
The platform does no grading or publishing of its own.

- Where to start: [CLAUDE.md](CLAUDE.md) (rules, layout, how to run) and `.claude/rules/` (per-directory rules).
- The repo is code-first: no separate design docs. Early design docs are archived as closed issues labelled "文档存档".
- Research: [research/README.md](research/README.md).

## Getting started (new teammates, read this first)

This repo is also a team project for a machine-learning course. You can do two things here:

1. **Write trading strategies**: bring your own ideas, research and data, and build them into the four steps of a
   quant strategy (alpha, portfolio construction, risk management, execution).
2. **Co-maintain the core engine**: the backtest engine is written from scratch in QuantConnect's style
   (`quantlab/engine/`). If something is wrong or missing, send code.

### First time (about 30 minutes)

Install [uv](https://docs.astral.sh/uv/), git, Node 22 and pnpm (for the local console), then:

```bash
git clone git@github.com:allenyan513/quant-lab.git && cd quant-lab
uv sync                                     # install dependencies
uv run ql data pull                         # download the data to data/ (about 4 GB, a few minutes)
uv run ql backtest momentum_top20 --start 2015-01-01    # run an example strategy; prints annual return, Sharpe, max drawdown
./scripts/dev.sh                            # local site: http://localhost:5173/ (dashboard at /dashboard/)
```

The online dashboard is https://lab.sweetvaluelab.com/dashboard : create an account there (Google, or email and password; an email account
confirms its address with a 6-digit code). The local dashboard (`./scripts/dev.sh`) asks for the same account; locally everyone is a read-only member.

Nothing to configure: `.env.dev` in the repo already has the data endpoint and the database account. Data is read-only
and the database account can only read and write research and backtest results, so nothing you do locally can touch
the production data or the website.

### Write a strategy: a folder in `strategies/`

```bash
uv run ql new news_sentiment "News sentiment" --description "Top 30 stocks by after-hours news sentiment"
uv run ql backtest news_sentiment --start 2015-01-01
```

`ql new` generates `strategies/news_sentiment/`; its `config.json` holds the title, the author (your `git config user.name`
and email) and the description. A site lists the strategy folders in its own code: your local site (`./scripts/dev.sh`)
shows it at once, the online site once it is merged into `main`. `main.py` is a working skeleton of QuantConnect's four-step framework
(alpha, portfolio construction, risk management, execution; `quantlab/engine/framework.py`). Each step is a
component: swap in a ready-made one or write your own, and change only the step you want to study.
A full example: `strategies/momentum_framework/`.

Backtests run on your laptop only. Every `ql backtest` records itself in the shared database (with your git email),
uploads its equity curve, and sends its run directory (orders, log, charts) to the site: the strategy page shows each
run's annual return, Sharpe ratio and max drawdown, and you can tick several runs to overlay them on one chart. Online,
a strategy's backtests show once the strategy is on `main`. A run of code that differs from the site's copy of the
strategy (another branch, unmerged changes) is flagged "Other code"; so is a modified engine (fill rules or statistics:
`quantlab/engine/brokerage.py`, `statistics.py`). That doesn't block you; it just tells everyone the run isn't
comparable with the others.

### Your own data: `data/mine/`

Everything else under `data/` is downloaded and managed by the program, don't touch it. **`data/mine/` is yours**
(news, social media, data from other APIs, your own tables and factors). The program never touches it and it's not in git.

```python
import pandas as pd
from quantlab.core import settings
from quantlab.data import mine

df = pd.DataFrame({"sid": [...], "date": [...], "known_date": [...], "score": [...]})   # conventions: quantlab/data/mine.py
mine.save("news_sentiment", df, settings.load().data_root)
```

`known_date` is "the day this row became known". Get it right and backtests can't peek into the future. To read it:
`self.mine("news_sentiment")` in a strategy, `DataPortal(store).mine("news_sentiment")` in research; both return only
the rows known at that time. `uv run ql data mine` lists your tables.

### Writing and submitting code

- Just talk to your Claude; it reads [CLAUDE.md](CLAUDE.md) first.
- Work on a branch (`feature/<topic>`) and open the PR against `dev` (`gh pr create --base dev`).
  **Never push to `dev` or `main` directly.**
- Strategies live in `strategies/<name>/`. Big changes to the core in `quantlab/` (engine, data) start with an issue.
