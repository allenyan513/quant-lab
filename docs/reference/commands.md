# Commands

Every `ql` command, in two groups: the user commands `ql --help` lists, and the operations commands under `ql admin`, with one line on what it does and who can run it. Run any of them with `uv run ql …`, and add `--help` for every option.

## Who can run what

```mermaid
flowchart LR
    C["a ql command"] --> R{"what does it touch?"}
    R -->|"reads the data,<br/>your own run folders"| A["anyone<br/>(.env.dev, which every clone has)"]
    R -->|"writes the shared data,<br/>the bucket or the database"| O["owner only<br/>(.env.prod)"]
    R -->|"fetches from FMP"| F["needs an FMP key<br/>(and owner, to write)"]
```

| Mark | Means |
|---|---|
| **anyone** | Works on your laptop with the settings in git (`.env.dev`). Studies are recorded in the shared database and their run folders uploaded: that is the one write your account may do (backtests stay on your laptop for now) |
| **owner** | Writes the shared data, the bucket or the database beyond those records. On your laptop the data is a read-only copy and your database account (`qclab_member`) can't write, so these are refused with a message saying so. Allen runs them with `QUANTLAB_ENV_FILE=.env.prod` |
| **FMP** | Downloads from FMP: needs `FMP_API_KEY` in your `.env`. All of these also write data, so on the shared data they are owner only |
| **local** | Works only on a data directory or database of your own (the fake data), never the shared one |

Why it is split this way: [Accounts and permissions](../how-it-works/9-accounts-and-permissions.md).

## Everyday commands

```bash
uv run ql doctor                                     # is this laptop ready? (says how to fix what isn't)
uv run ql data pull                                  # first time: copy the data to your laptop
uv run ql new                                        # a new strategy folder that runs as it is: it asks each step
uv run ql research my_idea                           # run its research.ipynb: train the model and save it
uv run ql backtest my_idea                           # run its main.py: statistics here, the full report in report.html
uv run ql list                                       # every strategy, its last backtest and its paper account
uv run ql paper start my_idea                        # a background node trades it forward on simulated money
uv run ql paper list                                 # every node and its account (also: ql paper logs, ql paper stop)
```

## User commands: ql --help

Built around a strategy: each command takes its name and finds its file in `strategies/<name>/` by a fixed name, never by
an option. `ql --help` lists only these (the course version, 2026-12-03; the rest wait under `ql admin`).

| In `strategies/<name>/` | Used by |
|---|---|
| `main.py` | `ql backtest <name>` runs its one `QCAlgorithm` subclass |
| `research.ipynb` | `ql research <name>` runs it from top to bottom and saves the outputs into it |
| `config.json` | every command: author, description, parameters, outputs and paper trading |

| Command | What it does | Who |
|---|---|---|
| `ql doctor` | Check the settings, the data (there and recent), the data source and database (reachable; both optional), every `config.json`, and the notebook runner. Each problem comes with the command that fixes it; exits 1 if any check fails | anyone |
| `ql data pull [<remote>] [--version …] [--tables …] [--raw [--endpoint …] [--from …] [--to …]]` | Copy a data version to your laptop; without a remote, from the master in your settings. `--raw` also copies the archived FMP responses (`raw/`), filtered by endpoint and day | anyone |
| `ql new` | Ask, one step at a time, and check each answer before the next: name (lowercased; no spaces; not taken), author and email (from git), template, description (optional, one sentence), each parameter (a number stays a number; `version` must be a model that exists), paper trading; then a summary to confirm. Ctrl-C stops and writes nothing | anyone |
| `ql new <name> [--template ml] [--description …] [--param k=v] [--paper-trade]` | The same without questions (also `--author`, `--email`). Template `ml`: a `research.ipynb` that trains a model (split by time, train, test, save) and a `main.py` that trades with it. Any other template is a strategy's name: its code is copied (not its `model_*.py` files, which it keeps using by version, and never its outputs), with its `research.ipynb`, or a notebook that studies the features it reads when it has none | anyone |
| `ql list` | Every strategy: whether it has a research notebook, its last finished backtest (annual return, Sharpe), its description | anyone |
| `ql research <name> [--timeout 600]` | Run `research.ipynb` on this environment's Python kernel, in the strategy's folder, and save the outputs into it. What it prints is shown as it runs; a cell that fails stops it and says which | anyone |
| `ql backtest <name>` | Backtest over the window in `main.py`. Prints the statistics and writes `report.html` in the run folder (opens in any browser, offline). The run stays on this laptop: for now nothing is recorded or uploaded (`SHARE` in `quantlab/engine/backtest.py`) | anyone |
| `ql backtest <name> --param k=v` | Override a parameter for this run (repeatable) | anyone |
| `ql backtest <name> --evaluate 12` | Afterwards, put the strategy's insights on the ruler with a 12-month horizon | anyone |
| `ql paper start <name> [--every 10m]` | Trade the days due now (the first time: open the account, place the first orders), then leave a background node that trades each new day once its data is there. No node starts if that first tick fails | anyone |
| `ql paper list` | Every node (`running`, `stopped`, `crashed`) with its account: since, last day, equity, return against SPY, the last tick | anyone |
| `ql paper logs <name> [-n 30]` | The node's log | anyone |
| `ql paper stop <name>` | Stop the node after the tick in progress; the account stays and `ql paper start` carries it on | anyone |
| `ql backtest <name> --run-dir <dir>` | Write the run folder there instead (with sharing on, such a run is still neither recorded nor uploaded) | anyone |

A name that doesn't exist gets the nearest names (`did you mean momentum_top20?`) and, on a terminal, a prompt to type it
again. An unknown command gets the same help (`ql backtst` → `did you mean backtest?`). `ql` alone prints the help.

`ql backtest` also takes `--data <dir>` (another data directory) and `--objects-dir <dir>` (another shared `object_store` folder). The backtest window is not an option: it lives in `set_start_date` / `set_end_date`.
How they work: [The engine](../how-it-works/5-engine.md), [Strategies are folders](../how-it-works/6-strategies.md), [Research tools](../how-it-works/8-research-tools.md).

Moved under `ql admin` on 2026-12-03, unchanged: `data status`, `data catalog`, `data mine`, `features list`, `study feature`,
`results list`, `paper list`, `paper try`, `web`; and new there: `backtest list`, `backtest show`, `paper enable`.

## Admin commands: ql admin --help

Running production (the data, the features, the daily pipeline, the database), fake data, the local server, and the research tools.
Most write the shared data, so they are owner only; the "anyone" ones read or work on your own copy.

### Data and features

| Command | What it does | Who |
|---|---|---|
| `ql admin data status` | Which day the data reaches, and rows per table | anyone |
| `ql admin data catalog [--write <file>]` | Describe the data: each table's range, securities per year, known biases | anyone |
| `ql admin data mine` | List your own tables in `data/mine/` | anyone |
| `ql admin features list` | Every registered feature: what it needs, its source, its definition | anyone |
| `ql admin store versions` | List the data versions; `*` marks the current one | anyone |
| `ql admin store info` | Rows and date range of each table | anyone |
| `ql admin data check [--date …]` | Run the data checks on the current version | anyone |
| `ql admin data gc [--keep-days 30] [--yes]` | Delete old versions from your laptop's copy (lists first; deletes only with `--yes`) | anyone |
| `ql admin data blocked` | Whether the daily update is stuck on a check, where, and how to release it | anyone |
| `ql admin data suspects --kind <cap, price or split>` | Suspect market caps or prices not yet reviewed, or splits keeping a stock in quarantine | anyone |
| `ql admin data review --kind … --symbol … --from … --verdict <real or wrong> --by …` | Record a person's verdict on a suspect value | owner |
| `ql admin data load [--years 3] [--from …]` | First load of a new data directory from FMP | FMP |
| `ql admin data update [--date …]` | Bring the data up to a trading day's close (what the pipeline does first) | FMP, owner |
| `ql admin data backfill --from …` | Fill in history before the load's start; resumable | FMP, owner |
| `ql admin data add-delisted [--from …]` | Add companies from FMP's delisted list | FMP, owner |
| `ql admin data french` | Fetch the Fama-French factors from Ken French's library | owner |
| `ql admin features build --grid D --date …` or `--from … --to …` | Compute features for days and write them as a new data version; `--only a,b` for some columns | owner |
| `ql admin features build … --dry-run` | Compute and print coverage, write nothing | anyone |
| `ql admin features build … --stage <dir>` | Compute year by year into local files, for a long backfill | anyone |
| `ql admin features push <dir>` | Write the staged files as one data version | owner |

How they work: [Data](../how-it-works/2-data.md), [The feature library](../how-it-works/7-features.md).

### The daily pipeline

In the cloud, Cloud Scheduler calls the same code over HTTP. How it works: [The daily pipeline](../how-it-works/4-daily-pipeline.md).

| Command | What it does | Who |
|---|---|---|
| `ql admin job daily [--as-of …]` | The daily pipeline on this machine: update, check, features, result files | owner |
| `ql admin job watchdog` | Is every result file for the next trading day there? Prints the problems | anyone (alerts only from the cloud) |
| `ql admin job start <daily or watchdog> [--as-of …]` | Ask the online service to run it (reruns, backfills) | owner |
| `ql admin job rollback <version>` | Point the data's current version back, holding the pipeline lock | owner (or a local data directory) |
| `ql admin results try <name> [--date …]` | Run one day of a strategy the way the pipeline does, without publishing; takes the same `--data` and `--objects-dir` as `ql backtest` | anyone |
| `ql admin results list` | Strategies with outputs on, their versions and horizons | anyone |
| `ql admin results produce <name> [--date …]` | Produce one day's result file, skipped if it exists. On a laptop it stays local | owner, to publish |
| `ql admin results history <name> --version … --from … --to …` | Before a version switch: write the new version's past results | owner |
| `ql admin paper run <name> [--date …]` | One night of paper trading, as the pipeline runs it. Refused with the read-only endpoint | owner |
| `ql admin paper try <name> --from <day>` | Replay it from that day to the next open under the paper rules, on your laptop; nothing is stored | anyone |

### Past backtests and paper trading

| Command | What it does | Who |
|---|---|---|
| `ql admin backtest list [<name>] [--limit 20]` | Past backtests, newest first, with annual return and Sharpe: this laptop's while sharing is off; with it on, everyone's from the database | anyone |
| `ql admin backtest show <run_id>` | One backtest: who ran it, the window, parameters, code and data versions, every statistic, its folder and dashboard page | anyone |
| `ql admin paper enable <name>` | Turn paper trading on in the strategy's `config.json`; commit it, and it runs every night once merged into `main` | anyone |
| `ql admin paper list` | Strategies with paper on, and their running account | anyone |

### Local server, database and fake data

| Command | What it does | Who |
|---|---|---|
| `ql admin web [--port 8000] [--reload]` | Run the API and the built site locally. `./scripts/dev.sh` runs it for you | anyone |
| `ql admin db status` | Which migrations in `sql/` the database hasn't run | anyone |
| `ql admin db migrate` | Run them. The online database is migrated only this way, before the release that needs it | owner (or a local database) |
| `ql admin fixtures make <dir> [--companies 80]` | Make a fake data directory (80 companies, 2019–2024) with a few fake backtests | anyone |
| `ql admin fixtures seed [--days 30]` | Put fake pipeline runs and result files into a database, for the fake-data site | local |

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
| `./scripts/dev.sh` | The local site with live reload: API on port 8010, site on http://localhost:5173/ (dashboard at `/dashboard/`, these docs at `/docs`). `API_PORT=… WEB_PORT=…` change the ports |
| `./scripts/check.sh` | The check before a pull request: ruff, the file rules (`scripts/check_files.py`), the fast tests of every area the branch changed, and `tsc` + `vitest` if `web/` changed. `--all` runs every fast test. Claude Code runs it by itself before `gh pr create` |
| `uv run pytest tests/engine -m "not slow"` | While writing: the fast tests of one area, in seconds |
| `uv run pytest` | Every test, slow ones included (about 3 minutes). CI runs this on the release; rarely needed locally |

Fake data, without any settings, for trying things safely:

```bash
QUANTLAB_ENV_FILE= uv run ql admin fixtures make <dir>
QUANTLAB_ENV_FILE= QUANTLAB_DATA=<dir> uv run ql backtest momentum_framework
```
