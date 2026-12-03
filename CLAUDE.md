# QuantLab

The product is called **QuantLab** everywhere people read it (UI, docs, comments; Allen 2026-12-01). `quant-lab` stays only in names
that point at something: the GitHub repo, folder paths, cloud resources (`api-quant-lab`, the Worker `quant-lab-console`, alert policies).

A quant research and backtesting platform on FMP data, with strategies written the QuantConnect way. What it is and how teammates
use it: [README.md](README.md). Per-directory rules are in `.claude/rules/` and load automatically.
The docs for people (tutorials and how each part works) are `docs/*.md`, shown at `/docs` of the site (`web/src/docs/`); `.claude/rules/`
keeps the rules, the docs explain. A change that makes a page untrue fixes the page in the same PR (`tests/test_docs.py` catches names that vanish).

Each strategy with outputs on (`"outputs": {"enabled": true, ...}` in `strategies/*/config.json`, read by `quantlab/engine/strategy_config.py`)
writes one result file per day (`quantlab/outputs.py`); that is the platform's only output. With `"paper_trade": {"enabled": true}` the pipeline
also runs it forward every night on simulated money (`quantlab/paper.py`, bucket `paper/`). A strategy's name is its folder name.

## Who can do what

- Allen is the owner: only he merges PRs, moves `dev` into `main`, releases the service, and holds `.env.prod` (full database and bucket access).
  "Risk" items in a PR wait for his review.
- Everyone else works with read-only data and the database account `qclab_member`. That is by design: **don't try to get around it**.

## Rules

1. **Read data only through `DataPortal`** (`quantlab/data/portal.py`): it returns only rows knowable at "now". No `Store.read` or raw Parquet in features,
   models or algorithms (only the writers in `quantlab/data/`). `DataPortal(store, as_of=None)` (sees the future) only in `quantlab/research/`,
   or elsewhere as the base that `.at(day)` portals are made from and for calendar/latest-day lookups; never handed to feature, model or algorithm code.
2. **One copy of the data, in the bucket; only production code writes it.** Local `data/` is a read-only cache through `/files` (`quantlab/data/mirror.py`):
   to change production data, change the code and merge to `main`. One database (qclab). Details: `.claude/rules/deploy.md`.
3. **Explain interface changes in the PR.** Changing a signature, deleting something, changing what a column means or anything agreed with the website:
   write it under "Risk" for Allen's review. Pure additions (table, column, optional parameter): just do it.
4. **One thing per PR, in order** (table → data → features/research → UI). Migrations only add new files, numbered on; existing ones never change.
5. **What is published never changes**: daily result files are written once per strategy and day and never rewritten (to correct, switch to a new version).
6. **`legends/` is read-only**: reference only; don't change, import or commit it.
7. **UI uses only `web/src/design/`** (the Terminal design system); a missing component is built from its tokens and atoms. `web/src/design-system.test.ts` checks.

## Layout

```
quantlab/  contracts/ (schemas, errors)  core/ (settings, db, run records)  data/ (store, portal, FMP ingest, checks)  testing/ (fake data)
           features/ models/ research/  engine/ (QC-style backtest and trading)  outputs.py (daily results)  api/ (/api, the site and /dashboard, /files)  jobs/ (pipeline)
strategies/  research/  web/  sql/  tests/  scripts/  docs/ (the docs site's pages)
```

## Running

```bash
uv sync
uv run ruff check && uv run pytest       # must pass on your machine before a PR: CI does not run on PRs into dev
pnpm --dir web test                      # if you touched web/
./scripts/dev.sh                         # local site at http://localhost:5173/ (dashboard: /dashboard/)
```

Tests never use real data, FMP or cloud services (fixtures: `tests/conftest.py`, cases: `quantlab/testing/cases.py`).
Settings: `.env.dev` (in git) < `.env` < environment, read only in `quantlab/core/settings.py` (see its docstring); secrets never go in `.env.dev`.

## Git

Branch `feature|fix|chore/<topic>` from `dev`; `gh pr create --base dev` (the default branch is `main` = production). The PR description starts with
"Risk": what changed, what it affects, how it was checked, how to roll back. No auto-deploy; never deploy from a local machine.
CI (`.github/workflows/ci.yml`) runs the full tests only on the `dev` -> `main` PR; for a PR into `dev`, "how it was checked" means the local run above.
