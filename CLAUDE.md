# QuantLab

The product is called **QuantLab** everywhere people read it (UI, docs, comments; Allen 2026-12-01). `quant-lab` stays only in names
that point at something: the GitHub repo, folder paths, cloud resources (`api-quant-lab`, alert policies).

An open-source (Apache-2.0) quant research and backtesting platform on FMP data, with strategies written as Python classes.
It runs on your own laptop with your own FMP key; a Google Cloud deployment is optional (`quantlab/cloud/`, the `cloud` extra). What it is and how people
use it: [README.md](README.md). Per-directory rules are in `.claude/rules/` and load automatically.
The docs for people (tutorials and how each part works) are `docs/*.md`, read on GitHub; `.claude/rules/`
keeps the rules, the docs explain. A change that makes a page untrue fixes the page in the same PR (`tests/test_docs.py` catches names that vanish).

Each strategy with outputs on (`"outputs": {"enabled": true, ...}` in `strategies/*/config.json`, read by `quantlab/engine/strategy_config.py`)
writes one result file per day (`quantlab/live/outputs.py`); that is the platform's only output. Live trading runs only on laptops: `ql live start <name>`
leaves a node (`quantlab/live/node.py`) trading it forward in a Docker container (`quantlab/live/docker.py`, `Dockerfile.node`), one node per strategy and broker, in `data/live/<name>/<broker>/`: `sim` (the default) is simulated money
(`quantlab/live/paper.py`; until 2026-12-21 its own command, `ql paper`), `--broker ibkr` an IBKR paper account (`DU...`) through IB Gateway, where the node sends the orders itself (`quantlab/live/trade.py`). A running node answers read-only over HTTP on `127.0.0.1` and its own port (`quantlab/live/api.py`), and shows itself as a page there (`quantlab/live/page.py`). A live node never writes data: the data node does, the one container with `data/` writable (`ql-data`, `quantlab/live/data_node.py`, `ql data node start`; `ql live start` starts it too; in cloud mode the data node is the cloud service); it serves the one page that writes, the review of what the updates left out (`quantlab/live/data_api.py`, `data_page.py`, on `127.0.0.1` with no sign-in; it lists the live nodes too, shown only: starting and stopping one stays on the command line), and Docker brings the nodes back after a restart (the containers' restart policy; `ql autostart` is gone since 2026-12-21). Backtests stay on the laptop that ran them. A strategy's name is its folder name.

## Who can do what

- Allen is the owner: only he merges PRs, moves `dev` into `main`, releases his cloud service, and holds `~/.config/quantlab/prod.env` (his bucket's keys).
  "Risk" items in a PR wait for his review.
- Everyone else runs QuantLab on their own machine with their own FMP key. The data they pull is FMP's: it stays on their machine and is
  never published, committed or served (`/files` serves only `results/`).

## Rules

1. **Read data only through `DataPortal`** (`quantlab/data/portal.py`): it returns only rows knowable at "now". No `Store.read` or raw Parquet in features,
   models or algorithms (only the writers in `quantlab/data/`). `DataPortal(store, as_of=None)` (sees the future) only in `quantlab/research/`,
   or elsewhere as the base that `.at(day)` portals are made from and for calendar/latest-day lookups; never handed to feature, model or algorithm code. `tests/test_point_in_time.py` checks.
2. **The data is local, pulled from FMP with your own key, and never handed out.** No database: run records, checks and verdicts are files beside the data
   (`quantlab/data/notes.py`). With the cloud extra the master copy can be a bucket (`QUANTLAB_DATA_ORIGIN=gs://…`): local `data/` is then its cache
   (`quantlab/data/mirror.py`) and only production code writes it (change the code and merge to `main`). Details: `.claude/rules/deploy.md`.
3. **Explain interface changes in the PR.** Changing a signature, deleting something, changing what a column means or the daily result file format:
   write it under "Risk" for Allen's review. Pure additions (table, column, optional parameter): just do it
   (a new column is recorded with `UPDATE_TABLES=1 uv run pytest tests/test_contracts.py`; a removed or changed one fails there).
4. **One thing per PR, in order** (table → data → features/research → UI).
5. **What is published never changes**: daily result files are written once per strategy and day and never rewritten (to correct, switch to a new version).
6. **`legends/` is read-only**: reference only; don't change, import or commit it (`tests/test_repo_files.py` checks).

## Layout

```
quantlab/  core/ (settings, logging, errors)  data/ (table schemas, store, portal, FMP ingest, checks, lock, notes)  testing/ (fake data)
           features/ models/ (how a model is found; each model is strategies/<name>/model_<version>.py) research/  engine/ (backtest and trading)  live/ (daily result files, live nodes on a simulated broker or IBKR)  jobs/ (pipeline, run records)
           cloud/ (optional, the `cloud` extra: bucket, HTTP service /tasks /files; nothing else imports it)
           cli/ (the whole `ql` command line: one file per command or group, named after it; it only parses, calls the core and prints; core code never imports it)
strategies/  research/  tests/  scripts/  docs/ (the docs, read on GitHub)
```

Imports go at the top of the file. One inside a function says why on its line (`# lazy: loads pandas`): only for a slow third-party
package (pandas, pyarrow, psycopg, ...), a dev dependency, or a `try` that reports the failure. Import the module, not its function
(`sync.remote_of`), when tests replace that function.

## Running

```bash
uv sync                                  # the dev group brings the cloud extra too, so its tests run
uv run pytest tests/engine -m "not slow" # while writing: the fast tests of the area you are changing (seconds)
./scripts/check.sh                       # before a PR (a Claude Code hook runs it before `gh pr create`): ruff, the fast tests
                                         # of every area the branch changed. CI then runs everything on the PR
```

Don't run the whole suite (`uv run pytest`, about 4 minutes) after each change: CI runs it on every PR into `dev` or `main`.
A test of 2 s or more is marked `@pytest.mark.slow` (end-to-end; `check.sh` skips it) or `@pytest.mark.guard` (guards a past
mistake, so it runs anyway); in CI an unmarked test over 6 s fails, and so does a skipped one (`QUANTLAB_NO_SKIPS`). CI runs the tests without the dev
dependencies (with the `cloud` extra), as production has none; a test that needs one (matplotlib, lightgbm) is marked `@pytest.mark.laptop`. The check's area map is in `scripts/check.sh`.

Tests never use real data, FMP or cloud services (fixtures: `tests/conftest.py`, cases: `quantlab/testing/cases.py`).
Settings: `.env` (made from `.env.example`, with your own FMP key) < `~/.config/quantlab/prod.env` (Allen's, with `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env`) < environment, read only in `quantlab/core/settings.py` (see its docstring; `tests/test_settings_and_threads.py` checks). `QUANTLAB_MODE` (`local` by default, `cloud` for the owner's deployment, which the `Dockerfile` sets) is the one switch between
the two ways QuantLab runs; nothing else (a file in `data/`, an address being set) decides it. The repository is public: no settings file is in git, and no password or token in any tracked file (`tests/test_repo_files.py` checks).

## Git

Branch `feature|fix|chore/<topic>` from `dev`; `gh pr create --base dev` (the default branch is `main` = production). The PR description starts with
"Risk": what changed, what it affects, how it was checked, how to roll back. No auto-deploy; never deploy from a local machine.
CI (`.github/workflows/ci.yml`) runs the full tests on every PR into `dev` or `main`; "how it was checked" still names `./scripts/check.sh` (paste its last line).
