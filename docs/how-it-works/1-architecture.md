# Architecture at a glance

QuantLab is one cloud service, one bucket, one database and your laptop. This page shows what runs where, who writes what, and which path a request takes, then maps the repo's folders to those parts.

## What runs where

```mermaid
flowchart LR
    CS[Cloud Scheduler] -->|"/tasks"| CR["Cloud Run<br/>api-quant-lab"]
    L[Your laptop] -->|"/files"| CR
    L -->|member account| DB[("Neon database<br/>qclab")]
    CR --> B[("Bucket<br/>the only copy of the data")]
    CR --> DB
    CR -->|prices, statements| FMP[FMP API]
```

| Part | What it is | What it does |
|---|---|---|
| Cloud Run service `api-quant-lab` | The Python app (`quantlab/api/app.py`), one Docker image | `/tasks`: the daily pipeline. `/files`: the data entry point for laptops. `/health`: no token |
| The bucket `quantlab-data-703253475033` | Google Cloud Storage | **The only copy of the data**: every table, every version, the daily result files, backtest run files |
| Neon database `qclab` | Postgres | Records: pipeline runs (`job_runs`), data checks, review verdicts, backtests and studies (`experiments`) |
| Cloud Scheduler | Two Google Cloud jobs, made by `scripts/scheduler.sh` | Calls `/tasks/daily/start` every 30 minutes on weekday evenings, and `/tasks/watchdog` at 21:30 US Eastern |
| Your laptop | The repo, `uv run ql ...` | Research, backtests and paper trading, on a read-only copy of the data |

The service keeps no state of its own: its data directory is only a cache of the bucket on the instance's temporary disk, and it scales to zero between requests.

## Who writes what

```mermaid
flowchart TB
    P["Daily pipeline<br/>(Cloud Run, merged code only)"] -->|"new data versions,<br/>daily result files"| B[(Bucket)]
    P -->|"job_runs, data_checks"| DB[(Database)]
    L[Your laptop] -->|"your run files<br/>PUT /files/runs/…, write-once"| B
    L -->|"experiments, backtest_curves<br/>(member account)"| DB
    A["Owner, ql admin data review"] -->|"review verdicts"| DB
```

| Thing | Written by | Never by |
|---|---|---|
| Data tables (prices, statements, features…) | The daily pipeline, running merged code on Cloud Run | Laptops: their copy is read-only |
| Daily result files (`results/<strategy>/<date>.json`) | The daily pipeline, once per strategy and day | Anyone, a second time: a written file never changes |
| Your backtest's run files (`runs/<run_id>/`) | Your laptop, through `PUT /files/runs/...`, only for a run already registered in the database, write-once | Anyone else, and not over an existing file |
| Backtest and study records (`experiments`, `backtest_curves`) | Your laptop, with the member database account | — |
| Review verdicts | The owner, with `ql admin data review` | Members |

Why it is built this way, and what each account may do: [Accounts and permissions](9-accounts-and-permissions.md).

## Request paths

### Laptop to the data

```mermaid
sequenceDiagram
    participant L as Laptop (ql)
    participant C as Cloud Run /files
    participant B as Bucket
    L->>C: GET /files/CURRENT (read token)
    C->>B: read
    B-->>C: version name
    C-->>L: version name
    L->>C: GET /files/manifests/VERSION.json
    L->>C: GET /files/core/prices_daily/2024/HASH.parquet
    C-->>L: streamed, checked against the manifest's sha256
```

Your laptop has no Google Cloud account. It reads the bucket through the service's `/files`, with the read token from your `.env`, at the service's own `run.app` address (`QUANTLAB_DATA_ORIGIN`). Only `CURRENT` and files under `manifests/`, `core/`, `features/`, `models/`, `runs/` and `results/` can be read; the raw FMP responses are not served. How the cache works: [Data: from FMP to your laptop](2-data.md).

Your laptop talks to the database directly, with the member account in your `.env` if you have one.

### Scheduler to the pipeline

Cloud Scheduler calls `POST /tasks/daily/start` with the master token. The service starts the real run as a second request to itself and answers 202 within about 10 seconds. Details: [The daily pipeline](4-daily-pipeline.md).

## How the cloud is configured

The repo holds no deploy configuration for Cloud Run: the owner manages the service in the Google Cloud console, and a merge to `main` builds a new revision there. All settings the code reads are environment variables, read in one place, `quantlab/core/settings.py`:

| Layer | Where | What is in it |
|---|---|---|
| 1. `.env` | Your laptop, not in git: you get it from Allen | The read-only data entry point and its token, and optionally the member database account (the names are in `.env.example`) |
| 2. `~/.config/quantlab/prod.env` | Allen's laptop only, not in git | The full-rights values, read on top of `.env` only with `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env` |
| 3. Environment variables | Your shell, or the Cloud Run service | Override both files. The cloud uses only these: the image contains no `.env` file |

No settings file is in git: the repository is public. `QUANTLAB_ENV_FILE=` (empty) reads no file: that is how tests and the fake data run with nothing online configured.

## Where things are in the repo

| Folder | What it holds |
|---|---|
| `quantlab/core/` | Settings, database connections and migrations, run records, logging, the platform's error types (`errors.py`) |
| `quantlab/data/` | Every table's schema (`schemas.py`), the store and its versions, `DataPortal`, the FMP client and ingesters, the daily update, checks, quarantine, the bucket cache |
| `quantlab/features/` | The stock universe, feature definitions, building the features table |
| `quantlab/models/` | How the platform finds a scoring model and scores a trained one (`trained.py`). The models themselves live with their strategy: `strategies/<name>/model_<version>.py` |
| `quantlab/research/` | Research tools for any strategy: panels, evaluation, the experiment registry; the only package allowed to see the future. A product's own research code lives with its notebooks in `research/` |
| `quantlab/engine/` | The QuantConnect-style engine: algorithms, backtests, the framework models |
| `quantlab/live/` | Running strategies forward every day: the daily result files (`outputs.py`, the platform's only output) and paper trading (`paper.py`). The engine computes; this package decides what runs and stores it |
| `quantlab/jobs/` | The daily pipeline, the deadline check, alerts, the `/tasks` endpoints |
| `quantlab/api/` | The HTTP service: `/files`, the tokens, `/health` |
| `quantlab/cli/` | The `ql` command line, one file per command or group, named after it (`ql backtest` is `backtest.py`). It only reads arguments, calls the packages above and prints; none of them imports it |
| `quantlab/testing/` | The fake data generator and test cases |
| `strategies/` | One folder per strategy (`main.py`, `research.ipynb`, `config.json`, `README.md`); the folder name is the strategy's name |
| `research/` | Notebooks, one folder per topic |
| `sql/` | Database migrations, numbered, add-only |
| `tests/` | The tests, on fake data only |
| `scripts/` | `check.sh` (the checks before a pull request) and `scheduler.sh` (sets up Cloud Scheduler and the alert emails) |
| `docs/` | These pages |

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/api/app.py` | How the service is put together: `/tasks`, `/files`, `/health` |
| `quantlab/api/files.py` | The data entry point: what can be read, the write-once `PUT` |
| `quantlab/core/settings.py` | Every environment variable and the `.env` layers |
| `quantlab/jobs/schedule.py` | The two crons and their time zone (their only copy) |
| `scripts/scheduler.sh` | Creates the scheduler jobs and alert emails from those crons |
| `Dockerfile` | The service's image: Python code, strategies and `sql/`, no `.env` |
