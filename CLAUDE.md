# quant-lab

Our own quant platform: FMP data only, strategies written the QuantConnect way; engine, factors and research are general-purpose.
It does no business: its one output is a daily result per live strategy (`quantlab/outputs.py` → `results/<strategy>/<date>.json` in the bucket,
read from `/files/results/…` with the read-only token). Live now: `long_12m` (most likely to beat SPY over 12 months), `short_7d` (7-trading-day return rank).
`quantlab/sweetvaluelab/` (sweetvaluelab.com grades, `/v1`) is to be handed to the quant-trading project and deleted; the platform touches it only at
`WIRING` in `tests/test_boundary.py`, don't add more.

## People

- **Owner: Allen.** Only he merges PRs, decides when `dev` goes into `main`, releases the service, and holds `.env.prod`
  (`qclab_writer`, writable bucket; emergencies only). "Risk" items in a PR wait for his review.
- **Teammates** (an ML course project; not professional programmers): read-only data and the database account `qclab_member`.
  Not being able to write is by design: **don't work around it**. Own data in `data/mine/`; a strategy starts with
  `ql new <name> "<display name>"`, code in `strategies/<name>/`. PRs go to `dev`; big changes to `quantlab/` start with an issue. Start: README "Getting started".
- Reply in the language the person writes in. Reports on changes include the few lines of core code that carry the logic.
  Explain each ML step with a figure and plain words.

## Docs and language

- Code-first: the code, tests, this file and `.claude/rules/*.md` (loaded per directory) are the docs. No design docs: small changes → PR description,
  discussions → issue, lasting rules → `.claude/rules/` (current state, not history). Old design docs are closed issues labelled `文档存档`;
  comments citing `docs/…` or "contract K7" point there, the code wins, drop such references when you touch them.
- Everything written in the repo is English. Chinese remains only in stored or published data (`grades.py`, `sql/` migrations, `horizon` values,
  `/v1` error texts, `grading.py` summary keys like `过线`): keep it byte-exact, and grep before translating any Chinese literal.

## Rules

1. **Read data only through `DataPortal`** (`quantlab/data/portal.py`): it returns only rows knowable at "now". No `Store.read` or raw Parquet in factors,
   models or algorithms (only the writers in `quantlab/data/`). `DataPortal(store, as_of=None)` (sees the future) only in `quantlab/research/`,
   the engine's evaluation and `quantlab/sweetvaluelab/scores.py`.
2. **One copy of the data, in the bucket; only production code writes it.** Local `data/` is a read-only cache through `/files` (`quantlab/data/mirror.py`):
   to change production data, change the code and merge to `main`. One database (qclab); locally you are `qclab_member`. Details: `.claude/rules/deploy.md`.
3. **Explain interface changes in the PR.** Changing a signature, deleting something, changing what a column means or anything agreed with the website:
   write it under "Risk" for Allen's review. Pure additions (table, column, optional parameter): just do it.
4. **One thing per PR, in order** (table → data → factors/research → UI). Migrations only add new files, numbered on; existing ones never change.
5. **What is published never changes**: grades once per "date + version" (correct with a new version); daily results files are never rewritten.
6. **`legends/` is read-only**: reference only; don't change, import or commit it.
7. **UI uses only `web/src/design/`** (the Terminal design system); a missing component is built from its tokens and atoms. `web/src/design-system.test.ts` checks.

## Layout

```
quantlab/  contracts/ (schemas, errors)  core/ (settings, db, run records)  data/ (store, portal, FMP ingest, checks)  testing/ (fake data)
           factors/ models/ research/  engine/ (QC-style backtest and trading)  outputs.py (daily results)  api/ (/api, /console, /files)  jobs/ (pipeline)
           sweetvaluelab/ (grades, to be handed over)
strategies/  research/  web/  sql/  tests/  scripts/
```

## Running

```bash
uv sync
uv run ruff check && uv run pytest       # must pass before a PR
pnpm --dir web test                      # if you touched web/
./scripts/dev.sh                         # local console at http://localhost:5173/console/
```

Tests never use real data, FMP or cloud services (fixtures: `tests/conftest.py`, cases: `quantlab/testing/cases.py`).
Settings: `.env.dev` (in git) < `.env` < environment, read only in `quantlab/core/settings.py` (see its docstring); secrets never go in `.env.dev`.

## Git

Branch `feature|fix|chore/<topic>` from `dev`; `gh pr create --base dev` (the default branch is `main` = production). The PR description starts with
"Risk": what changed, what it affects, how it was checked, how to roll back. No auto-deploy; never deploy from a local machine.
