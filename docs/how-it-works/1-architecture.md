# Architecture at a glance

QuantLab is your laptop, your FMP key and a data directory. No database, no account, no server. A cloud deployment (a bucket and a scheduled service) is an optional extra. This page shows what runs where and who writes what, then maps the repo's folders to those parts.

## What runs where

```mermaid
flowchart LR
    FMP[FMP API] -->|your key| L["Your laptop<br/>uv run ql …"]
    L --> D[("data/<br/>tables, versions, run records,<br/>checks, result files")]
    L -.->|optional: quantlab/cloud/| C["Bucket + Cloud Run service"]
```

| Part | What it is | What it does |
|---|---|---|
| Your laptop | The repo, `uv run ql ...` | Pulls data from FMP with your key, research, backtests, paper trading, the daily pipeline |
| `data/` | A directory of Parquet files and small JSON/CSV files | Every table and version, the daily result files, run directories, and the pipeline's own notes (run records, check results, review verdicts) |
| The cloud part (optional) | `quantlab/cloud/`, installed with `uv sync --extra cloud` | A bucket as the master copy of `data/`, and a service that runs the pipeline on a schedule and serves the result files: [Deploying to Google Cloud](9-cloud-deployment.md) |

## Who writes what

| Thing | Written by | Where |
|---|---|---|
| Data tables (prices, statements, features…) | The daily pipeline (`ql admin job daily`), one new version per run | `data/core/`, `data/features/`, `data/manifests/`, `data/CURRENT` |
| Daily result files | The daily pipeline, once per strategy and day; a written file never changes | `data/results/<strategy>/<date>.json` |
| Run records, check results, issues to review | Every data update, on a laptop or in the daily pipeline (`quantlab/jobs/runs.py`, `quantlab/data/quality.py`) | `data/jobs/runs/<day>.json`, `data/jobs/checks/`, `data/jobs/issues.json` |
| Verdicts on suspect data | The update (suspect values left out by default); you, with `ql data review` | `data/reviews.csv` |
| Studies and backtests | Your laptop: one run directory each, with `run.json` | `data/runs/<run_id>/` |
| Your own tables | You | `data/mine/`: nothing ever syncs or cleans it |

Writes that change the data hold the pipeline lock (`quantlab/data/lock.py`), so two runs never commit at once. All of it reads and writes through `quantlab/data/notes.py` or the store, which also push to the master copy when the cloud part is used.

## How settings are read

All settings the code reads are environment variables, read in one place, `quantlab/core/settings.py`:

| Layer | Where | What is in it |
|---|---|---|
| 1. `.env` | Your laptop, not in git: copied from `.env.example` | Your FMP key |
| 2. The file `QUANTLAB_ENV_FILE` names | Outside the repo, optional | Values read on top of `.env`, such as the owner's cloud keys (`~/.config/quantlab/prod.env`) |
| 3. Environment variables | Your shell, or a cloud service | Override both files |

No settings file is in git: the repository is public. `QUANTLAB_ENV_FILE=` (empty) reads no file: that is how the tests run with nothing real configured.

## Where things are in the repo

| Folder | What it holds |
|---|---|
| `quantlab/core/` | Settings, logging, the platform's error types (`errors.py`) |
| `quantlab/data/` | Every table's schema (`schemas.py`), the store and its versions, `DataPortal`, the data sources (`providers/`: FMP and the interface for others) and ingesters, the daily update, checks and the review queue, the pipeline lock, the notes beside the data, the cache of a master copy |
| `quantlab/features/` | The stock universe, feature definitions, building the features table |
| `quantlab/models/` | How the platform finds a scoring model and scores a trained one (`trained.py`). The models themselves live with their strategy: `strategies/<name>/model_<version>.py` |
| `quantlab/research/` | Research tools for any strategy: panels, evaluation, the experiment registry; the only package allowed to see the future. A product's own research code lives with its notebooks in `research/` |
| `quantlab/engine/` | The engine: algorithms, backtests, the framework models |
| `quantlab/live/` | Running strategies forward every day: the daily result files (`outputs.py`, the platform's only output) paper trading (`paper.py`) and live trading on an IBKR paper account (`trade.py`, `ibkr.py`). The engine computes; this package decides what runs and stores it |
| `quantlab/jobs/` | The daily pipeline, its run records, the deadline check, alerts |
| `quantlab/cloud/` | Optional, the `cloud` extra: the bucket, the HTTP service (`/tasks`, `/files`). Nothing else imports it |
| `quantlab/cli/` | The `ql` command line, one file per command or group, named after it (`ql backtest` is `backtest.py`). It only reads arguments, calls the packages above and prints; none of them imports it |
| `quantlab/testing/` | The fake data generator and test cases |
| `strategies/` | One folder per strategy (`main.py`, `research.ipynb`, `config.json`, `README.md`); the folder name is the strategy's name |
| `research/` | Notebooks, one folder per topic |
| `tests/` | The tests, on fake data only |
| `scripts/` | `check.sh` (the checks before a pull request) and `scheduler.sh` (the optional cloud schedule) |
| `docs/` | These pages |

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/core/settings.py` | Every environment variable and the `.env` layers |
| `quantlab/data/notes.py` | Reading and writing the small files beside the data |
| `quantlab/data/lock.py` | The pipeline lock |
| `quantlab/jobs/daily.py` | The daily pipeline |
| `quantlab/cloud/app.py` | The optional service: `/tasks`, `/files`, `/health` |
| `Dockerfile` | The optional service's image: Python code and strategies with the `cloud` extra, no `.env` |
