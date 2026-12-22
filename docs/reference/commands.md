# Commands

Every `ql` command, in two groups: the user commands `ql --help` lists, and the operations commands under `ql admin`, with one line on what it does and what it needs. Run any of them with `uv run ql …`, and add `--help` for every option.

## What a command needs

```mermaid
flowchart LR
    C["a ql command"] --> R{"what does it touch?"}
    R -->|"your data/"| A["anyone<br/>(nothing to set up)"]
    R -->|"fetches from FMP"| F["your FMP key<br/>(QUANTLAB_FMP_API_KEY)"]
    R -->|"a cloud deployment"| O["the cloud extra<br/>and its token"]
```

| Mark | Means |
|---|---|
| **anyone** | Works on your laptop, on your own `data/` |
| **FMP** | Downloads from FMP: needs `QUANTLAB_FMP_API_KEY` in your `.env` |
| **cloud** | Talks to a cloud deployment: needs `uv sync --extra cloud`, and the service's token ([Deploying to Google Cloud](../how-it-works/9-cloud-deployment.md)) |

## Everyday commands

```bash
uv run ql doctor                                     # is this laptop ready? (says how to fix what isn't)
uv run ql data info                                  # what it has: each table and the day it reaches
uv run ql new                                        # a new strategy folder that runs as it is: it asks each step
uv run ql research my_idea                           # run its research.ipynb
uv run ql backtest my_idea                           # run its main.py: statistics here, the full report in report.html
uv run ql list                                       # every strategy, its last backtest and its live account
uv run ql live start my_idea                         # a node, in a Docker container, trades it forward on simulated money
uv run ql live start my_idea --broker ibkr           # the same node on your IBKR paper account: it sends the orders itself
uv run ql live list                                  # every node and its account (also: ql live logs, ql live stop)
```

## User commands: ql --help

Built around a strategy: each command takes its name and finds its file in `strategies/<name>/` by a fixed name, never by
an option. `ql --help` lists only these; the rest wait under `ql admin`.

| In `strategies/<name>/` | Used by |
|---|---|
| `main.py` | `ql backtest <name>` runs its one `Algorithm` subclass |
| `research.ipynb` | `ql research <name>` runs it from top to bottom and saves the outputs into it |
| `config.json` | every command: author, description, parameters, outputs and paper trading |

| Command | What it does | Who |
|---|---|---|
| `ql doctor` | Check the settings, the data (there and recent), the data source (reachable; optional), every `config.json`, the notebook runner and the paper nodes. Each problem comes with the command that fixes it; exits 1 if any check fails | anyone |
| `ql data update [--years …] [--symbols …] [--source fmp] [--yes] [--fresh]` | The first time: fill `data/` from FMP with your key (`--source`: another data source, [Data sources](../how-it-works/12-data-sources.md)), the last `--years` (default 5) in four resumable stages (load every table in one pass, add the companies delisted in those years, the Fama-French factors, the features from a year after the start), after checking the key and plan and showing the cost. Afterwards: bring the data to the latest close and build the new days' features; a rerun after a stopped try reuses what it fetched (`--fresh` asks again) | FMP |
| `ql data node start [--years …] [--yes]`, `ql data node status`, `ql data node logs [-n 30]`, `ql data node stop` | The data node: a Docker container that does what `ql data update` does by itself, the first load (it asks first) and then every trading day from 18:30 New York. It serves a page at `http://127.0.0.1:8700/` with its state and the review of what it left out. Live nodes only read what it writes, and `ql live start` starts it too ([Live trading](../how-it-works/11-live-trading.md#the-data-node-writes-the-data-live-nodes-only-read-it)) | anyone |
| `ql data pull [<remote>] [--version …] [--tables …] [--raw [--endpoint …] [--from …] [--to …]]` | With a master copy (cloud mode, `QUANTLAB_DATA_ORIGIN`): copy one of its versions to your laptop; without a remote, from the master in your settings. `--raw` also copies the archived FMP responses (`raw/`), filtered by endpoint and day | anyone |
| `ql data review [--list] [--json] [--all] [--since …] [--notes]`, `ql data review --apply <file>` | Optional: the suspect values the updates left out (splits that don't add up, runs of caps and prices, dividends above the price), high priority only (the most traded stocks; `--all` for every one), one at a time; you answer real (put it back), wrong, not a stock, or skip. `--notes` adds the notes (new securities, ...). With `--kind … --symbol … --from … --verdict …` (or `--close <id>` for a note) it records one answer without questions. `--json` prints the queue for a program (an AI agent), and `--apply <file>` records a file of its verdicts, all checked first; a real verdict needs a source ([Letting an AI agent judge them](../how-it-works/4-daily-pipeline.md#letting-an-ai-agent-judge-them)). [Looking at what was left out](../how-it-works/4-daily-pipeline.md#looking-at-what-was-left-out) | anyone |
| `ql data info` | The data on your laptop: its version, the day it reaches, each table's rows and dates, and your own tables in `data/mine/` | anyone |
| `ql data versions [<remote>] [--limit 20]` | The versions you can pull, newest first, marking the newest and the one your laptop has | anyone |
| `ql new` | Ask, one step at a time, and check each answer before the next: name (lowercased; no spaces; not taken), author (from git), description (optional, one sentence); then a summary to confirm. Ctrl-C stops and writes nothing | anyone |
| `ql new <name> [--description …] [--param k=v] [--template …]` | The same without questions (also `--author`); a parameter that is a number stays a number, and `version` must be a model that exists. The new strategy is a copy of `strategies/stock_bonds_7030/`: 70% SPY and 30% IEF, rebalanced every six months. `--template` starts from something else. Template `ml`: a `research.ipynb` that trains a model (split by time, train, test, save) and a `main.py` that trades with it. Any other is a strategy's name: its code is copied (not its `model_*.py` files, which it keeps using by version, and never its outputs), with its `research.ipynb`, or a notebook that studies the features it reads when it has none | anyone |
| `ql list` | Every strategy: whether it has a research notebook, its last finished backtest (annual return, Sharpe), its description | anyone |
| `ql research <name> [--timeout 600]` | Run `research.ipynb` on this environment's Python kernel, in the strategy's folder, and save the outputs into it. What it prints is shown as it runs; a cell that fails stops it and says which | anyone |
| `ql backtest <name>` | Backtest over the window in `main.py`. Prints the statistics and writes `report.html` in the run folder (opens in any browser, offline). The run stays on this laptop: nothing is recorded or uploaded | anyone |
| `ql backtest <name> --param k=v` | Override a parameter for this run (repeatable) | anyone |
| `ql backtest <name> --evaluate 12` | Afterwards, put the strategy's insights on the ruler with a 12-month horizon | anyone |
| `ql live start <name> [--broker sim\|ibkr] [--every 10m]` | Start a node that keeps the strategy in memory, in a Docker container of its own (Docker Desktop must be open; the first start builds the image, which takes minutes), on simulated money (`sim`, the default) or on the IBKR paper account (`ibkr`: the Gateway and the account are checked first, and the node sends each open's orders itself, as market-on-open orders, before 09:30 ET): it trades the days due now (the first time: opens the account, places the first orders), then each new day once its data is there. If the strategy fails in that first tick, the node stops and the command says why | anyone |
| `ql live list` | Every node (`running`, `stopped`, `failed`, `crashed`) with its broker and account: since, last day, equity, return against SPY, the last tick, the port of its read-only API (`curl http://127.0.0.1:<port>/status`; [what it answers](../how-it-works/11-live-trading.md#ask-a-node-its-api)), and for an IBKR node whether the next open's orders are sent | anyone |
| `ql live logs <name> [-n 30] [--broker ...]` | The node's log (`--broker` only when the strategy has a node on both) | anyone |
| `ql live stop <name> [--broker ...]` | Stop the node after the tick in progress and remove its container; the account stays and `ql live start` carries it on. Orders already at IBKR stay there | anyone |
| `ql live check` | Connect to IB Gateway on this laptop, read-only: the IBKR paper account (`QUANTLAB_IB_ACCOUNT`), its money and positions | anyone |
| `ql backtest <name> --run-dir <dir>` | Write the run folder there instead (with sharing on, such a run is still neither recorded nor uploaded) | anyone |

A name that doesn't exist gets the nearest names (`did you mean momentum_top20?`) and, on a terminal, a prompt to type it
again. An unknown command gets the same help (`ql backtst` → `did you mean backtest?`). `ql` alone prints the help.

`ql backtest` also takes `--data <dir>` (another data directory) and `--objects-dir <dir>` (another shared `object_store` folder). The backtest window is not an option: it lives in `set_start_date` / `set_end_date`.
How they work: [The engine](../how-it-works/5-engine.md), [Strategies are folders](../how-it-works/6-strategies.md), [Research tools](../how-it-works/8-research-tools.md).

Moved under `ql admin` on 2026-12-03, unchanged: `data status`, `data catalog`, `data mine`, `features list`, `study feature`,
`results list`, `paper list`, `paper try`; and new there: `backtest list`, `backtest show`, `paper enable`.

`ql admin data suspects` and `ql admin data review` were removed on 2026-12-14: `ql data review` does both (`--list`, or `--kind … --symbol … --from … --verdict …`).

## Admin commands: ql admin --help

Running the data, the features and the daily pipeline, fake data, and the research tools.

### Data and features

| Command | What it does | Who |
|---|---|---|
| `ql admin features list` | Every registered feature: what it needs, its source, its definition | anyone |
| `ql admin data check [--date …]` | Run the data checks on the current version | anyone |
| `ql admin data gc [--keep-days 30] [--yes]` | Delete old versions from your laptop's copy (lists first; deletes only with `--yes`) | anyone |
| `ql admin data blocked` | Whether the daily update is stuck on a check, where, and how to release it | anyone |
| `ql admin features build --grid D --date …` or `--from … --to …` | Compute features for days and write them as a new data version; `--only a,b` for some columns | anyone |
| `ql admin features build … --dry-run` | Compute and print coverage, write nothing | anyone |
| `ql admin features build … --stage <dir>` | Compute year by year into local files, for a long backfill | anyone |
| `ql admin features push <dir>` | Write the staged files as one data version | anyone |

`ql data update` loads and updates the data (`quantlab/jobs/setup.py`, over `load()` in `quantlab/data/load.py` and `add_delisted()` in `quantlab/data/delisted.py`); the daily pipeline (`ql admin job daily`) also updates it, before writing the result files.

How they work: [Data](../how-it-works/2-data.md), [The feature library](../how-it-works/7-features.md).

### The daily pipeline

On the optional cloud deployment, Cloud Scheduler calls the same code over HTTP. How it works: [The daily pipeline](../how-it-works/4-daily-pipeline.md).

| Command | What it does | Who |
|---|---|---|
| `ql admin job daily [--as-of …]` | The daily pipeline on this machine: update, check, features, result files | FMP |
| `ql admin job watchdog` | Is every result file for the next trading day there? Prints the problems | anyone (alerts only from the cloud) |
| `ql admin job start <daily or watchdog> [--as-of …]` | Ask a cloud deployment to run it (reruns, backfills); only in cloud mode (`QUANTLAB_MODE=cloud`) | cloud |
| `ql admin job rollback <version>` | Point the data's current version back, holding the pipeline lock | anyone |
| `ql admin results try <name> [--date …]` | Run one day of a strategy the way the pipeline does, without publishing; takes the same `--data` and `--objects-dir` as `ql backtest` | anyone |
| `ql admin results list` | Strategies with outputs on, their versions and horizons | anyone |
| `ql admin results produce <name> [--date …]` | Produce one day's result file, skipped if it exists | anyone |
| `ql admin results history <name> --version … --from … --to …` | Before a version switch: write the new version's past results | anyone |
| `ql admin live try <name> --from <day>` | Replay it from that day to the next open on simulated money, on your laptop; nothing is stored | anyone |

### Past backtests

| Command | What it does | Who |
|---|---|---|
| `ql admin backtest list [<name>] [--limit 20]` | This laptop's past backtests, newest first, with annual return and Sharpe | anyone |
| `ql admin backtest show <run_id>` | One backtest: when it ran, the window, parameters, code and data versions, every statistic, its folder | anyone |

### Fake data

| Command | What it does | Who |
|---|---|---|
| `ql admin data fake <dir> [--companies 80]` | Make a fake data directory (80 companies, 2019–2024) with a few fake backtests | anyone |

### Research tools

Research itself happens in notebooks ([Research tools](../how-it-works/8-research-tools.md)); these put a feature or a model on the ruler from the command line and record it.

| Command | What it does | Who |
|---|---|---|
| `ql admin study feature <name> [--horizon 12] [--grid M] [--negate]` | Put one feature on the ruler and record the study | anyone |
| `ql admin study model <version> [--horizon 12]` | Put a model (`strategies/<name>/model_<version>.py`) on the ruler | anyone |
| `ql admin study baseline [--draws 1000] [--horizon 12]` | The random baseline: how large a main metric luck gives | anyone |
| `ql admin study list [--name …] [--limit 30]` | Recorded studies, newest first | anyone |
| `ql admin lab ablate --add <column> [--horizon 3]` | Does adding a column help the preset's model? Trains both, compares, records | anyone |
| `ql admin lab presets` | The ablation presets and their baseline features | anyone |

## Outside ql

| Command | What it does |
|---|---|
| `./scripts/check.sh` | The check before a pull request: ruff, the fast tests of every area the branch changed. `--all` runs every fast test. Claude Code runs it by itself before `gh pr create` |
| `uv run pytest tests/engine -m "not slow"` | While writing: the fast tests of one area, in seconds |
| `uv run pytest` | Every test, slow ones included (about 4 minutes). CI runs this on every pull request; rarely needed locally |

Fake data, without any settings, for trying things safely:

```bash
QUANTLAB_ENV_FILE= uv run ql admin data fake <dir>
QUANTLAB_ENV_FILE= QUANTLAB_DATA=<dir> uv run ql backtest momentum_framework
```
