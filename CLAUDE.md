# QuantLab

The product is called **QuantLab** everywhere people read it (UI, docs, comments; Allen 2026-12-01). `quant-lab` stays only in names
that point at something: the GitHub repo, folder paths, cloud resources (`api-quant-lab`, the Worker `quant-lab-console`, alert policies).

A quant research and backtesting platform on FMP data, with strategies written the QuantConnect way. What it is and how teammates
use it: [README.md](README.md). Per-directory rules are in `.claude/rules/` and load automatically.
The docs for people (tutorials and how each part works) are `docs/*.md`, shown at `/docs` of the site (`web/src/docs/`); `.claude/rules/`
keeps the rules, the docs explain. A change that makes a page untrue fixes the page in the same PR (`tests/test_docs.py` catches names that vanish).

Each strategy with outputs on (`"outputs": {"enabled": true, ...}` in `strategies/*/config.json`, read by `quantlab/engine/strategy_config.py`)
writes one result file per day (`quantlab/live/outputs.py`); that is the platform's only output. Paper trading runs on laptops for now: `ql paper start <name>`
leaves a background node (`quantlab/live/node.py`) trading it forward on simulated money in `data/paper/<name>/`; the cloud's nightly paper step is off (`CLOUD` in `quantlab/live/paper.py`). A strategy's name is its folder name.

## Who can do what

- Allen is the owner: only he merges PRs, moves `dev` into `main`, releases the service, and holds `~/.config/quantlab/prod.env` (full database and bucket access).
  "Risk" items in a PR wait for his review.
- Everyone else works with read-only data and the database account `qclab_member`. That is by design: **don't try to get around it**.

## Rules

1. **Read data only through `DataPortal`** (`quantlab/data/portal.py`): it returns only rows knowable at "now". No `Store.read` or raw Parquet in features,
   models or algorithms (only the writers in `quantlab/data/`). `DataPortal(store, as_of=None)` (sees the future) only in `quantlab/research/`,
   or elsewhere as the base that `.at(day)` portals are made from and for calendar/latest-day lookups; never handed to feature, model or algorithm code. `tests/test_point_in_time.py` checks.
2. **One copy of the data, in the bucket; only production code writes it.** Local `data/` is a read-only cache through `/files` (`quantlab/data/mirror.py`):
   to change production data, change the code and merge to `main`. One database (qclab). Details: `.claude/rules/deploy.md`.
3. **Explain interface changes in the PR.** Changing a signature, deleting something, changing what a column means or anything agreed with the website:
   write it under "Risk" for Allen's review. Pure additions (table, column, optional parameter): just do it
   (a new column is recorded with `UPDATE_TABLES=1 uv run pytest tests/test_contracts.py`; a removed or changed one fails there).
4. **One thing per PR, in order** (table → data → features/research → UI). Migrations only add new files, numbered on; existing ones never change (`scripts/check_files.py` checks).
5. **What is published never changes**: daily result files are written once per strategy and day and never rewritten (to correct, switch to a new version).
6. **`legends/` is read-only**: reference only; don't change, import or commit it (`tests/test_repo_files.py` checks).
7. **UI uses only `web/src/design/`** (the Terminal design system); a missing component is built from its tokens and atoms. `web/src/design-system.test.ts` checks; `web/src/design/` itself is not changed.

## Layout

```
quantlab/  core/ (settings, db, run records, errors)  data/ (table schemas, store, portal, FMP ingest, checks)  testing/ (fake data)
           features/ models/ (how a model is found; each model is strategies/<name>/model_<version>.py) research/  engine/ (QC-style backtest and trading)  live/ (daily result files, paper trading)  api/ (/api, the site and /dashboard, /files)  jobs/ (pipeline)
           cli/ (the whole `ql` command line: one file per command or group, named after it; it only parses, calls the core and prints; core code never imports it)
strategies/  research/  web/  sql/  tests/  scripts/  docs/ (the docs site's pages)
```

## Running

```bash
uv sync
uv run pytest tests/engine -m "not slow" # while writing: the fast tests of the area you are changing (seconds)
./scripts/check.sh                       # before a PR (a Claude Code hook runs it before `gh pr create`): ruff, the file rules, the fast tests
                                         # of every area the branch changed, tsc + vitest if web/ changed. CI does not run on PRs into dev
./scripts/dev.sh                         # local site at http://localhost:5173/ (dashboard: /dashboard/)
```

Don't run the whole suite (`uv run pytest`, about 3 minutes) after each change: CI runs it on the `dev` -> `main` release PR.
A test of 2 s or more is marked `@pytest.mark.slow` (end-to-end; `check.sh` skips it) or `@pytest.mark.guard` (guards a past
mistake, so it runs anyway); in CI an unmarked test over 6 s fails, and so does a skipped one (`QUANTLAB_NO_SKIPS`). CI runs the tests without the dev
dependencies, as production has none; a test that needs one (matplotlib, lightgbm) is marked `@pytest.mark.laptop`. The check's area map is in `scripts/check.sh`.

Tests never use real data, FMP or cloud services (fixtures: `tests/conftest.py`, cases: `quantlab/testing/cases.py`).
Settings: `.env` (made from `.env.example`; the read token comes from Allen) < `~/.config/quantlab/prod.env` (Allen's, with `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env`) < environment, read only in `quantlab/core/settings.py` (see its docstring; `tests/test_settings_and_threads.py` checks). The repository is public: no settings file is in git, and no password or token in any tracked file (`tests/test_repo_files.py` checks).

## Git

Branch `feature|fix|chore/<topic>` from `dev`; `gh pr create --base dev` (the default branch is `main` = production). The PR description starts with
"Risk": what changed, what it affects, how it was checked, how to roll back. No auto-deploy; never deploy from a local machine.
CI (`.github/workflows/ci.yml`) runs the full tests only on the `dev` -> `main` PR; for a PR into `dev`, "how it was checked" means `./scripts/check.sh` (paste its last line).
