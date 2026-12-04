# QuantLab

QuantLab is a command-line app for building stock-trading strategies with machine learning.
You download 20 years of US stock data to your laptop. Then, for each strategy, a notebook trains a model that ranks stocks.
A backtest trades the model's picks day by day over past years, and a paper-trading node keeps trading them forward on simulated money.
Strategies are written in QuantConnect's style (a class with `initialize()` and scheduled events).
The core logic lives in `quantlab/`, apart from the command line in `quantlab/cli/`, and the same core already powers a web dashboard.

It is our team's final project for *Programming for AI* and *Machine Learning*.

## Run it on a fresh machine

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs Python 3.12 and every dependency, and git.
It is tested on macOS.

```bash
git clone https://github.com/allenyan513/quant-lab.git
cd quant-lab
uv sync                      # Python 3.12 and the dependencies, into .venv/ (a minute or two)
```

Nothing to configure for now: `.env.dev` in the repo holds the address of the data and its read-only token.
When the repository goes public, that file leaves git, and you put the `.env` file you were given in the `quant-lab` folder instead.
Graders find it with our submission; teammates get it from Allen. The names it needs are listed in [.env.example](.env.example).

```bash
uv run ql doctor             # checks settings, data, strategies; every problem comes with the command that fixes it
uv run ql data pull          # downloads the data to data/ (about 4 GB, a few minutes)
```

## Use it

`uv run ql` alone prints these steps. A strategy is a folder in `strategies/`.

```bash
uv run ql new                # make a strategy: asks for each answer (name, author, template, parameters) and checks it
uv run ql research my_idea   # runs strategies/my_idea/research.ipynb: loads, cleans, splits by time, trains, tests, saves the model
uv run ql backtest my_idea   # runs main.py with the saved model (never retrains): statistics, and report.html to open
uv run ql list               # every strategy, its last backtest and its paper account
uv run ql paper start my_idea  # trades it forward on simulated money in a background process; ql paper list | logs | stop
```

Bad input is caught with a message saying what to do. Try `uv run ql backtest nope` or `uv run ql paper start my_idea --every 10x`.

### Where the machine learning is

| Step | Where |
|---|---|
| Data: load, clean, split by time | `research.ipynb` of a strategy made by `ql new` (the `ml` template, `quantlab/engine/registry.py`): monthly rows of features known on each day, rows with gaps dropped, training years before 2024, test years after, with a one-month gap |
| Train | the same notebook: scikit-learn's `HistGradientBoostingClassifier` predicts whether a stock beats the market next month |
| Evaluate | the same notebook, on the test years: accuracy against the base rate, ROC AUC, and the return of the model's top 20 picks |
| Use it in the app | the notebook saves `model.pkl`; `main.py` loads it in `initialize()` (a clear error if it is missing or saw the test years) and buys the top picks each month |
| A larger model | `strategies/short_7d/`: LightGBM over 25 features ranks stocks by their next 7 trading days; research in `research/02_grades_short/` |

## Docs

The tutorials and the technical docs are Markdown pages in [docs/](docs/index.md), so GitHub shows them. Start with these:

1. [Set up](docs/tutorials/1-setup.md)
2. [Write and backtest your first strategy](docs/tutorials/3-first-strategy.md)
3. [Point in time](docs/how-it-works/3-point-in-time.md): the one rule behind every read, so a backtest never sees the future

`./scripts/dev.sh` serves them as a site, with the dashboard, at http://localhost:5173/ (this needs Node and pnpm as well).

## Layout

```
quantlab/    the core: data/ (point-in-time reads), features/, models/, engine/ (backtest and trading), live/ (paper trading), api/
             cli/ (the ql command: it only parses arguments, calls the core and prints)
strategies/  one folder per strategy: main.py, config.json, research.ipynb
research/    the team's research notebooks
tests/       about 700 tests on fake data: uv run pytest -m "not slow"
web/         the dashboard and docs site (React)
```

## For teammates

- Talk to your Claude; it reads [CLAUDE.md](CLAUDE.md) first.
- Work on a branch from `dev` (`feature/<topic>`) and run `./scripts/check.sh`.
  Open the PR against `dev` (`gh pr create --base dev`). The description starts with "Risk": what changed, what it affects, how you checked it.
  **Never push to `dev` or `main` directly.**
- Allen reviews and merges.
- Big changes to the core in `quantlab/` (engine, data) start with an issue.
