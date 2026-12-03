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
| **anyone** | Works on your laptop with the settings in git (`.env.dev`). Backtests and studies are recorded in the shared database and their run folders uploaded: that is the one write your account may do |
| **owner** | Writes the shared data, the bucket or the database beyond those records. On your laptop the data is a read-only copy and your database account (`qclab_member`) can't write, so these are refused with a message saying so. Allen runs them with `QUANTLAB_ENV_FILE=.env.prod` |
| **FMP** | Downloads from FMP: needs `FMP_API_KEY` in your `.env`. All of these also write data, so on the shared data they are owner only |
| **local** | Works only on a data directory or database of your own (the fake data), never the shared one |

Why it is split this way: [Accounts and permissions](../how-it-works/9-accounts-and-permissions.md).

## Everyday commands

```bash
uv run ql data pull                                  # first time: copy the data to your laptop
uv run ql new my_idea --description "One sentence"   # a new strategy folder (with a research notebook)
uv run ql backtest run my_idea                       # backtest it
uv run ql backtest list                              # past backtests, newest first
uv run ql backtest show <run_id>                     # one of them in full
uv run ql paper enable my_idea                       # paper trade it every night (once merged into main)
./scripts/dev.sh                                     # your local site: http://localhost:5173/ and /dashboard/
```

## User commands: ql --help

What a teammate does with the read-only data, in four steps: get the data, research (in notebooks, no command), write and
backtest a strategy, paper trade it. `ql --help` lists only these.

| Command | What it does | Who |
|---|---|---|
| `ql data pull [<remote>] [--version …] [--tables …]` | Copy a data version to your laptop; without a remote, from the master in your settings | anyone |
| `ql data status` | Which day the data reaches, and rows per table | anyone |
| `ql new <name> [--description …]` | Create `strategies/<name>/` with a working skeleton and a research notebook | anyone |
| `ql backtest run <name>` | Backtest over the window in the strategy's code; record it and upload its run folder. A strategy that trains models also gets each model's in-sample against out-of-sample result | anyone |
| `ql backtest run <name> --param k=v` | Override a parameter for this run (repeatable) | anyone |
| `ql backtest run <name> --evaluate 12` | Afterwards, put the strategy's insights on the ruler with a 12-month horizon | anyone |
| `ql backtest run <name> --run-dir <dir>` | Write the run folder there instead; then it is neither recorded nor uploaded | anyone |
| `ql backtest list [<name>] [--limit 20]` | Past backtests, newest first, with annual return and Sharpe: everyone's from the database, or this laptop's when there is none | anyone |
| `ql backtest show <run_id>` | One backtest: who ran it, the window, parameters, code and data versions, every statistic, its folder and dashboard page | anyone |
| `ql paper enable <name>` | Turn paper trading on in the strategy's `config.json`; commit it, and it runs every night once merged into `main` | anyone |
| `ql paper list` | Strategies with paper on, and their running account | anyone |

`ql backtest run` also takes `--data <dir>` (another data directory) and `--objects-dir <dir>` (another shared `object_store` folder). The backtest window is not an option: it lives in `set_start_date` / `set_end_date`.
How they work: [The engine](../how-it-works/5-engine.md), [Strategies are folders](../how-it-works/6-strategies.md), [Paper trading](../how-it-works/11-paper-trading.md).

Until 2026-12-03 `ql backtest <name>` ran a backtest; it is now `ql backtest run <name>`. The other former user commands
(`data catalog`, `data mine`, `features list`, `study feature`, `results list`, `paper try`, `web`) moved under `ql admin`, unchanged.

## Admin commands: ql admin --help

Running production (the data, the features, the daily pipeline, the database), fake data, the local server, and the research tools.
Most write the shared data, so they are owner only; the "anyone" ones read or work on your own copy.

### Data and features

| Command | What it does | Who |
|---|---|---|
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
| `ql admin live <name> [--date …]` | Run one day of a strategy the way the pipeline does, without publishing; takes the same `--data` and `--objects-dir` as `ql backtest run` | anyone |
| `ql admin results list` | Strategies with outputs on, their versions and horizons | anyone |
| `ql admin results produce <name> [--date …]` | Produce one day's result file, skipped if it exists. On a laptop it stays local | owner, to publish |
| `ql admin results history <name> --version … --from … --to …` | Before a version switch: write the new version's past results | owner |
| `ql admin paper run <name> [--date …]` | One night of paper trading, as the pipeline runs it. Refused with the read-only endpoint | owner |
| `ql admin paper try <name> --from <day>` | Replay it from that day to the next open under the paper rules, on your laptop; nothing is stored | anyone |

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
QUANTLAB_ENV_FILE= QUANTLAB_DATA=<dir> uv run ql backtest run momentum_framework
```
