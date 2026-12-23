# Glossary

The words QuantLab uses, each in one line, with the page that explains it. Grouped by where you meet them.

## Data

| Term | Means | More |
|---|---|---|
| **sid** | QuantLab's own integer id for a security. It never changes, even when the ticker does, so every table keys on it | [Data](../how-it-works/2-data.md#sids-not-tickers) |
| **symbol, ticker** | The ticker a security traded under *on a given day* (`AAPL`). In a strategy, a `Symbol` object whose `.value` is that ticker; turn tickers into sids with `portal.sids([...])` | [Data](../how-it-works/2-data.md#sids-not-tickers) |
| **known_date** | The day a row became knowable: the publication day for a statement, the day itself for a price | [Point in time](../how-it-works/3-point-in-time.md#why-it-matters) |
| **as_of** | The "now" a `DataPortal` reads at. A date means 00:00 of that day; `None` means everything, the future included (research only) | [Point in time](../how-it-works/3-point-in-time.md#the-rule) |
| **visible_through** | The last trading day that has closed at `as_of`. A read returns only rows with `known_date` on or before it | [Point in time](../how-it-works/3-point-in-time.md#the-rule) |
| **data version** | One complete, frozen state of all the tables, named by time and a hash (`2026-12-02T1544Z-9d8af2`). Every update makes a new one; old ones stay readable | [Data](../how-it-works/2-data.md#versions-the-store) |
| **manifest** | The file `manifests/<version>.json` that lists which data files make up each table in one data version | [Data](../how-it-works/2-data.md#versions-the-store) |
| **CURRENT** | A one-line file in the data directory naming the version in effect. An update moves it last, so a failed update changes nothing; a rollback just points it back | [Data](../how-it-works/2-data.md#versions-the-store) |
| **mode** | `QUANTLAB_MODE`: `local` (the default: `data/` is the only copy) or `cloud` (a bucket holds the master copy and `data/` mirrors it). The one switch between the two ways QuantLab runs | [Data](../how-it-works/2-data.md#optional-a-master-copy-and-data-as-its-cache) |
| **master, mirror** | Optional. In cloud mode (`QUANTLAB_DATA_ORIGIN` set), the master (the "source of truth") is a copy of the data elsewhere, such as a cloud bucket, and `data/` is a mirror: a cache that downloads files from the master as you read them. Without it, `data/` is the only copy | [Data](../how-it-works/2-data.md#optional-a-master-copy-and-data-as-its-cache) |
| **pipeline** (daily pipeline) | `ql admin job daily` (on the cloud deployment, every weekday evening): update the data, check it, build the features, write each strategy's result file. The only thing that writes the tables | [The daily pipeline](../how-it-works/4-daily-pipeline.md) |
| **watchdog** | The check that every strategy with outputs on has its result file for the next trading day; on the cloud deployment it runs at 21:30 (US Eastern) and alerts if not | [The daily pipeline](../how-it-works/4-daily-pipeline.md#the-watchdog-and-alerts) |

## Features

| Term | Means | More |
|---|---|---|
| **grading day, rating day, D** | The day a score or a result is for. Everything about D uses data up to the D−1 close. For the daily pipeline it is the next trading day (or today, before today's close) | [The feature library](../how-it-works/7-features.md#the-daily-grid-and-the-monthly-grid) |
| **feature** | One number per stock per day computed only from data known before that day (`roic`, `momentum_12_1`, `rsi_14`). A function registered with `@feature` | [The feature library](../how-it-works/7-features.md#what-a-feature-is) |
| **features table** | The table with every feature for every candidate stock and rating day; one row per `sid`, `date`, `grid` | [The feature library](../how-it-works/7-features.md#the-features-table) |
| **daily grid, monthly grid** | The features table's two sets of rows: `grid = "D"` for every trading day, `grid = "M"` for the first trading day of each month (copies of the daily rows) | [The feature library](../how-it-works/7-features.md#the-daily-grid-and-the-monthly-grid) |
| **stock pool, universe** | `us_top3000_adv1m`: roughly the 3,000 largest US common stocks trading at least $1M a day, decided point in time each day. The `in_universe` column | [The feature library](../how-it-works/7-features.md#the-stock-pool) |

## Strategies and the engine

| Term | Means | More |
|---|---|---|
| **strategy** | A folder `strategies/<name>/` with a `main.py` (one `Algorithm` subclass) and a `config.json`. The folder name is its name | [Strategies are folders](../how-it-works/6-strategies.md) |
| **insight** | A strategy's view on one stock: up, down or flat, for how long (`period`), optionally how strongly (`magnitude`), how sure (`confidence`), how much (`weight`) | [The engine](../how-it-works/5-engine.md) |
| **magnitude** | The insight field ranking strategies use for their score: higher means more favoured. The ruler reads it with `--evaluate` | [Research tools](../how-it-works/8-research-tools.md#grading-a-backtest) |
| **alpha** | Two meanings. (1) The **Alpha model**, the first framework step: your code that issues insights. (2) In a Fama-French regression, the return left after removing the known factors | [The engine](../how-it-works/5-engine.md), [Research tools](../how-it-works/8-research-tools.md#fama-french-factors) |
| **portfolio construction** | The second framework step: turns the active insights into target positions (in shares) | [The engine](../how-it-works/5-engine.md) |
| **risk model** (risk management) | The third framework step, run every day: trims targets or sells holdings (a stop-loss, a cap per stock) | [The engine](../how-it-works/5-engine.md) |
| **execution** | The fourth framework step: turns targets into market orders. Orders fill at the next open | [The engine](../how-it-works/5-engine.md) |
| **backtest** | One run of a strategy over its window in the past, with simulated fills, statistics and an equity curve. `ql backtest <name>` | [The engine](../how-it-works/5-engine.md) |
| **live day** (live mode) | A run of a single day that has no prices yet, the way the daily pipeline runs strategies with outputs on. `ql admin results try <name>`. Not live trading, which is not built yet | [The engine](../how-it-works/5-engine.md#single-day-live-mode) |
| **live account** | A strategy's account on your laptop (`a1`…), moved forward by a `ql live` node one trading day at a time, each day stored once: one running per strategy and broker | [Live trading](../how-it-works/11-live-trading.md) |
| **broker** | Where a node's orders go: `sim`, simulated money (the default), or `ibkr`, an IBKR paper account | [Live trading](../how-it-works/11-live-trading.md) |
| **IBKR account** | A strategy's account at IBKR (a paper account, `DU...`), traded by a `ql live --broker ibkr` node: the cash, positions and fills are the broker's, and the node sends each open's orders itself | [The IBKR broker](../how-it-works/13-ibkr.md) |
| **segment** | A stretch of a live account run by one start of the strategy; a code change or a node restart starts the next segment from the same cash, positions and waiting orders, with the strategy's memory fresh | [Live trading](../how-it-works/11-live-trading.md#a-new-segment-the-strategy-starts-again) |
| **code fingerprint** | A short hash of a strategy folder's `.py` files and its `config.json` parameters, recorded with every paper account segment. With the engine fingerprint (the fill rules and statistics) it tells whether two runs are comparable | [Strategies are folders](../how-it-works/6-strategies.md#the-code-fingerprint) |
| **outputs** | A strategy's switch (`"outputs": {"enabled": true, ...}` in `config.json`) to publish a result file every trading day | [Strategies are folders](../how-it-works/6-strategies.md#daily-result-files) |
| **result file** | `results/<name>/<date>.json`: one day's insights of a strategy with outputs on, wrapped with its version and data date. Written once, never changed. The platform's only output | [Strategies are folders](../how-it-works/6-strategies.md#daily-result-files) |

## Runs and research

| Term | Means | More |
|---|---|---|
| **run** | One execution of a backtest, a study or a live day, with its own folder `runs/<run id>/` (`run.json`, `log.txt`, …) | [The engine](../how-it-works/5-engine.md#the-run-folder) |
| **run id** | A run's name: its UTC start time and six random characters, `20261202T154959-30e305` | [The engine](../how-it-works/5-engine.md#the-run-folder) |
| **experiment** | A registered study: its run folder `runs/<run id>/` with `run.json` (`kind = study`), listed by `ql admin study list` | [Research tools](../how-it-works/8-research-tools.md#the-study-registry) |
| **study** | A recorded research run (`kind = study`): `ql admin study …`, `ql admin lab ablate`, or `with study(name, params)` in a notebook | [Research tools](../how-it-works/8-research-tools.md#the-study-registry) |
| **ruler** | The fixed test of a score: grade the pool S/A/B/C/D each month, and measure how much more often S beats SPY than the whole pool does (the main metric) | [Research tools](../how-it-works/8-research-tools.md#the-ruler) |
| **baseline** | (1) The random baseline: what the ruler gives random grades, i.e. what luck looks like. (2) In an ablation, the model without your new column | [Research tools](../how-it-works/8-research-tools.md#the-random-baseline) |
| **in sample, out of sample** | In sample: scored on the rows a model learned from (it has seen the answers, so it looks better than it is). Out of sample: scored on days the model never saw, the only fair test | [The engine](../how-it-works/5-engine.md#training-a-model-inside-a-backtest), [Research tools](../how-it-works/8-research-tools.md) |
| **rolling training** (walk-forward) | Train a model only on answers known by a day, score the days after it, then move on and train again; every score is out of sample. Inside a strategy: `self.train` | [The engine](../how-it-works/5-engine.md#training-a-model-inside-a-backtest) |

## Accounts

| Term | Means | More |
|---|---|---|
| **data source, adapter** | Where the data comes from (FMP so far), and the code that asks it QuantLab's questions and turns the answers into QuantLab's tables (`quantlab/data/providers/`). Chosen at the first load with `ql data update --source`, kept in `data/source.json` | [Data sources](../how-it-works/12-data-sources.md) |
| **FMP key** | `QUANTLAB_FMP_API_KEY` in your `.env`: your own Financial Modeling Prep key. QuantLab ships no data; everyone pulls with their own key | [Set up](../tutorials/1-setup.md) |
| **owner** | Allen: merges, releases, and runs the cloud deployment his other projects read result files from (its keys are in his `~/.config/quantlab/prod.env`) | [Deploying to Google Cloud](../how-it-works/9-cloud-deployment.md) |
| **data node** | The one writer of the data; live nodes only read it. On a laptop with its own data, the Docker container `ql-data` (`ql data node start`), which also serves a page with the review of the suspect values it left out. In cloud mode, the service that runs the daily pipeline and writes the master copy in the bucket | [Live trading](../how-it-works/11-live-trading.md#the-data-node-writes-the-data-live-nodes-only-read-it) |
| **master token** | `QUANTLAB_API_TOKEN`: the cloud service's credential for the scheduled jobs and `/files`. Never in the repo | [Deploying to Google Cloud](../how-it-works/9-cloud-deployment.md#settings) |
| **read token** | `QUANTLAB_READ_TOKEN`: lets another program read a cloud deployment's daily result files through `/files`, nothing else | [Deploying to Google Cloud](../how-it-works/9-cloud-deployment.md#settings) |
