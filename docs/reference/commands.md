# Commands

Every `ql` command, grouped the way `ql --help` groups them, with one line on what it does and who can run it. Run any of them with `uv run ql …`, and add `--help` for every option.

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
| **anyone** | Works on your laptop with the settings in git (`.env.dev`). Backtests and studies are recorded in the shared database and their run folders uploaded: that is the one write your account may do |
| **owner** | Writes the shared data, the bucket or the database beyond those records. On your laptop the data is a read-only copy and your database account (`qclab_member`) can't write, so these are refused with a message saying so. Allen runs them with `QUANTLAB_ENV_FILE=.env.prod` |
| **FMP** | Downloads from FMP: needs `FMP_API_KEY` in your `.env`. All of these also write data, so on the shared data they are owner only |
| **local** | Works only on a data directory or database of your own (the fake data), never the shared one |

Why it is split this way: [Accounts and permissions](../how-it-works/9-accounts-and-permissions.md).

## Everyday commands

```bash
uv run ql data pull                                  # first time: copy the data to your laptop
uv run ql new my_idea --description "One sentence"   # a new strategy folder
uv run ql backtest my_idea                           # backtest it
uv run ql backtest my_idea --param top=30            # one run with another parameter
uv run ql study feature roic --horizon 12            # put a feature on the ruler
uv run ql features list                              # every feature and its definition
./scripts/dev.sh                                     # your local site: http://localhost:5173/ and /dashboard/
```

## ql store, ql db, ql fixtures

The data directory's versions, the database's migrations, fake data (`quantlab/core/cli.py`).

| Command | What it does | Who |
|---|---|---|
| `ql store versions` | List the data versions; `*` marks the current one | anyone |
| `ql store info` | Rows and date range of each table | anyone |
| `ql store rollback <version>` | Point the current version back to an older one. Refused on a copy of the master: use `ql job rollback` | local |
| `ql db status` | Which migrations in `sql/` the database hasn't run | anyone |
| `ql db migrate` | Run them. The online database is migrated only this way, before the release that needs it | owner (or a local database) |
| `ql fixtures make <dir> [--companies 80]` | Make a fake data directory (80 companies, 2019–2024) with a few fake backtests | anyone |
| `ql fixtures seed [--days 30]` | Put fake pipeline runs and result files into a database, for the fake-data site | local |

## ql data

Load, update and check the data (`quantlab/data/cli.py`).

| Command | What it does | Who |
|---|---|---|
| `ql data pull [<remote>] [--version …] [--tables …]` | Copy a data version to your laptop; without a remote, from the master in your settings | anyone |
| `ql data status` | Which day the data reaches, and rows per table | anyone |
| `ql data check [--date …]` | Run the data checks on the current version | anyone |
| `ql data catalog [--write <file>]` | Describe the data: each table's range, securities per year, known biases | anyone |
| `ql data mine` | List your own tables in `data/mine/` | anyone |
| `ql data gc [--keep-days 30] [--yes]` | Delete old versions from your laptop's copy (lists first; deletes only with `--yes`) | anyone |
| `ql data blocked` | Whether the daily update is stuck on a check, where, and how to release it | anyone |
| `ql data suspects --kind <cap, price or split>` | Suspect market caps or prices not yet reviewed, or splits keeping a stock in quarantine | anyone |
| `ql data review --kind … --symbol … --from … --verdict <real or wrong> --by …` | Record a person's verdict on a suspect value | owner |
| `ql data load [--years 3] [--from …]` | First load of a new data directory from FMP | FMP |
| `ql data update [--date …]` | Bring the data up to a trading day's close (what the pipeline does first) | FMP, owner |
| `ql data backfill --from …` | Fill in history before the load's start; resumable | FMP, owner |
| `ql data add-delisted [--from …]` | Add companies from FMP's delisted list | FMP, owner |
| `ql data french` | Fetch the Fama-French factors from Ken French's library | owner |

## ql features

Build and list the features (`quantlab/features/cli.py`). How they work: [The feature library](../how-it-works/7-features.md).

| Command | What it does | Who |
|---|---|---|
| `ql features list` | Every registered feature: what it needs, its source, its definition | anyone |
| `ql features build --grid D --date …` or `--from … --to …` | Compute features for days and write them as a new data version; `--only a,b` for some columns | owner |
| `ql features build … --dry-run` | Compute and print coverage, write nothing | anyone |
| `ql features build … --stage <dir>` | Compute year by year into local files, for a long backfill | anyone |
| `ql features push <dir>` | Write the staged files as one data version | owner |

## ql study, ql lab

Research (`quantlab/research/cli.py`, `quantlab/research/lab/cli.py`). How they work: [Research tools](../how-it-works/8-research-tools.md).

| Command | What it does | Who |
|---|---|---|
| `ql study feature <name> [--horizon 12] [--grid M] [--negate]` | Put one feature on the ruler and record the study | anyone |
| `ql study model <version> [--horizon 12]` | Put a model from `quantlab/models/` on the ruler | anyone |
| `ql study baseline [--draws 1000] [--horizon 12]` | The random baseline: how large a main metric luck gives | anyone |
| `ql study list [--name …] [--limit 30]` | Recorded studies, newest first | anyone |
| `ql study short-train <version>` | Train the 7-day signal's model file. On a laptop the file stays local | anyone (production file: owner) |
| `ql lab ablate --add <column> [--horizon 3]` | Does adding a column help the preset's model? Trains both, compares, records | anyone |
| `ql lab presets` | The ablation presets and their baseline features | anyone |

## ql new, ql backtest, ql live

Strategies and the engine (`quantlab/engine/cli.py`). How they work: [The engine](../how-it-works/5-engine.md), [Strategies are folders](../how-it-works/6-strategies.md).

| Command | What it does | Who |
|---|---|---|
| `ql new <name> [--description …]` | Create `strategies/<name>/` with a working skeleton | anyone |
| `ql backtest <name>` | Backtest over the window in the strategy's code; record it and upload its run folder. A strategy that trains models also gets each model's in-sample against out-of-sample result | anyone |
| `ql backtest <name> --param k=v` | Override a parameter for this run (repeatable) | anyone |
| `ql backtest <name> --evaluate 12` | Afterwards, put the strategy's insights on the ruler with a 12-month horizon | anyone |
| `ql backtest <name> --run-dir <dir>` | Write the run folder there instead; then it is neither recorded nor uploaded | anyone |
| `ql live <name> [--date …]` | Run one day the way the daily pipeline does, without publishing | anyone |

`ql backtest` and `ql live` also take `--data <dir>` (another data directory) and `--objects-dir <dir>` (another shared `object_store` folder). The backtest window is not an option: it lives in `set_start_date` / `set_end_date`.

## ql results

Daily result files of strategies with outputs on (`quantlab/outputs.py`).

| Command | What it does | Who |
|---|---|---|
| `ql results list` | Strategies with outputs on, their versions and horizons | anyone |
| `ql results produce <name> [--date …]` | Produce one day's result file, skipped if it exists. On a laptop it stays local | owner, to publish |
| `ql results history <name> --version … --from … --to …` | Before a version switch: write the new version's past results | owner |

## ql paper

Paper trading: one account per strategy, run forward every night by the pipeline (`quantlab/paper.py`, [Paper trading](../how-it-works/11-paper-trading.md)).

| Command | What it does | Who |
|---|---|---|
| `ql paper list` | Strategies with paper on, and their running account | anyone |
| `ql paper try <name> --from <day>` | Replay it from that day to the next open under the paper rules, on your laptop; nothing is stored | anyone |
| `ql paper run <name> [--date …]` | One night, as the pipeline runs it. Refused with the read-only endpoint | owner |

## ql web

| Command | What it does | Who |
|---|---|---|
| `ql web [--port 8000] [--reload]` | Run the API and the built site locally. `./scripts/dev.sh` runs it for you | anyone |

## ql job

The daily pipeline and its checks (`quantlab/jobs/cli.py`). In the cloud, Cloud Scheduler calls the same code over HTTP. How it works: [The daily pipeline](../how-it-works/4-daily-pipeline.md).

| Command | What it does | Who |
|---|---|---|
| `ql job daily [--as-of …]` | The daily pipeline on this machine: update, check, features, result files | owner |
| `ql job watchdog` | Is every result file for the next trading day there? Prints the problems | anyone (alerts only from the cloud) |
| `ql job start <daily or watchdog> [--as-of …]` | Ask the online service to run it (reruns, backfills) | owner |
| `ql job rollback <version>` | Point the master's current version back, holding the pipeline lock | owner |

## Outside ql

| Command | What it does |
|---|---|
| `./scripts/dev.sh` | The local site with live reload: API on port 8010, site on http://localhost:5173/ (dashboard at `/dashboard/`, these docs at `/docs`). `API_PORT=… WEB_PORT=…` change the ports |
| `./scripts/check.sh` | The check before a pull request: ruff, the file rules (`scripts/check_files.py`), the fast tests of every area the branch changed, and `tsc` + `vitest` if `web/` changed. `--all` runs every fast test. Claude Code runs it by itself before `gh pr create` |
| `uv run pytest tests/engine -m "not slow"` | While writing: the fast tests of one area, in seconds |
| `uv run pytest` | Every test, slow ones included (about 3 minutes). CI runs this on the release; rarely needed locally |

Fake data, without any settings, for trying things safely:

```bash
QUANTLAB_ENV_FILE= uv run ql fixtures make <dir>
QUANTLAB_ENV_FILE= QUANTLAB_DATA=<dir> uv run ql backtest momentum_framework
```
