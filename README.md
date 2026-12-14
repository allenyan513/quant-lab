# QuantLab

QuantLab is an open-source command-line app for building stock-trading strategies with machine learning.
You pull years of US stock data (5 by default, up to 20) from [Financial Modeling Prep](https://site.financialmodelingprep.com/) (FMP) to your laptop with your own key. Then, for each strategy, a notebook trains a model that ranks stocks.
A backtest trades the model's picks day by day over past years, and a paper-trading node keeps trading them forward on simulated money.
Strategies are written in QuantConnect's style (a class with `initialize()` and scheduled events).
The core logic lives in `quantlab/`, apart from the command line in `quantlab/cli/`.

Everything runs on your laptop: no database, no account, no server. A Google Cloud deployment that runs the daily pipeline on a schedule
is optional ([Deploying to Google Cloud](docs/how-it-works/9-cloud-deployment.md)). It began as a team final project for *Programming for AI* and *Machine Learning*.

## Run it on a fresh machine

You need [uv](https://docs.astral.sh/uv/getting-started/installation/), which installs Python 3.12 and every dependency, and git.
It is tested on macOS.

```bash
git clone https://github.com/allenyan513/quant-lab.git
cd quant-lab
uv sync                      # Python 3.12 and the dependencies, into .venv/ (a minute or two)
```

**Make your `.env` and put your FMP key in it.** QuantLab ships no data: FMP's terms don't allow passing it on,
so everyone pulls their own, and it stays on their laptop.

```bash
cp .env.example .env         # then put your key after QUANTLAB_FMP_API_KEY=
uv run ql data update        # the first time: shows the cost, then about 2 hours for 5 years (Ctrl-C and rerun to continue)
uv run ql doctor             # checks settings, data, strategies; every problem comes with the command that fixes it
```

## Use it

`uv run ql` alone prints these steps. A strategy is a folder in `strategies/`.

```bash
uv run ql new                # make a strategy (70% SPY, 30% IEF to start from): asks name, author, description, and checks each answer
uv run ql backtest my_idea   # runs its main.py: statistics, and report.html to open
uv run ql data update        # once a day after the close: the latest prices and features
uv run ql list               # every strategy, its last backtest and its paper account
uv run ql paper start my_idea  # trades it forward on simulated money in a background process; ql paper list | logs | stop
```

A strategy with a machine-learning model takes one more step, the notebook that trains it:

```bash
uv run ql new ml_idea --template ml
uv run ql research ml_idea  # runs its research.ipynb: loads, cleans, splits by time, trains, tests, saves the model
uv run ql backtest ml_idea  # runs main.py with the saved model (never retrains)
```

Bad input is caught with a message saying what to do. Try `uv run ql backtest nope` or `uv run ql paper start my_idea --every 10x`.

### Where the machine learning is

| Step | Where |
|---|---|
| Data: load, clean, split by time | `research.ipynb` of a strategy made by `ql new <name> --template ml` (`quantlab/engine/registry.py`): monthly rows of features known on each day, rows with gaps dropped, training years before 2024, test years after, with a one-month gap |
| Train | the same notebook: scikit-learn's `HistGradientBoostingClassifier` predicts whether a stock beats the market next month |
| Evaluate | the same notebook, on the test years: accuracy against the base rate, ROC AUC, and the return of the model's top 20 picks |
| Use it in the app | the notebook saves `model.pkl`; `main.py` loads it in `initialize()` (a clear error if it is missing or saw the test years) and buys the top picks each month |
| A larger model | `strategies/short_7d/`: LightGBM over 25 features ranks stocks by their next 7 trading days |

## Docs

The tutorials and the technical docs are Markdown pages in [docs/](docs/index.md), so GitHub shows them. Start with these:

1. [Set up](docs/tutorials/1-setup.md)
2. [Write and backtest your first strategy](docs/tutorials/3-first-strategy.md)
3. [Point in time](docs/how-it-works/3-point-in-time.md): the one rule behind every read, so a backtest never sees the future


## Layout

```
quantlab/    the core: data/ (point-in-time reads), features/, models/, engine/ (backtest and trading), live/ (paper trading), jobs/ (the daily pipeline),
             cloud/ (optional: a bucket and the scheduled service, `uv sync --extra cloud`)
             cli/ (the ql command: it only parses arguments, calls the core and prints)
strategies/  one folder per strategy: main.py, config.json, research.ipynb
research/    research notebooks
tests/       about 700 tests on fake data: uv run pytest -m "not slow"
docs/        tutorials and how each part works
```

## Contributing

- Working with Claude Code? It reads [CLAUDE.md](CLAUDE.md) first.
- Work on a branch from `dev` (`feature/<topic>`) and run `./scripts/check.sh`.
  Open the PR against `dev` (`gh pr create --base dev`). The description starts with "Risk": what changed, what it affects, how you checked it.
  **Never push to `dev` or `main` directly.**
- The maintainer (Allen) reviews and merges.
- Big changes to the core in `quantlab/` (engine, data) start with an issue.
- Want QuantLab on another data source (a free one, say)? Write an adapter: [Data sources](docs/how-it-works/12-data-sources.md).

## License

Apache License 2.0: see [LICENSE](LICENSE) and [NOTICE](NOTICE).
