# quant-lab

Our own quant platform (rebuilt from scratch on 2026-11-18): FMP data only, strategies written the QuantConnect way; the backtest and trading engine, factors and research are all general-purpose.

**The platform does no business** (Allen 2026-11-26): it puts out only one thing, one result per live strategy per day (`quantlab/outputs.py`,
`results/<strategy ID>/<date>.json` in the bucket, read with the read-only token from `/files/results/…`). Whoever needs it reads it by strategy ID and does their own business.
The two strategies live now: `long_12m` (ranking of the stocks most likely to beat SPY over the next 12 months) and `short_7d` (ranking by return over the next 7 trading days).

The sweetvaluelab.com grades (five tiers S/A/B/C/D, publishing, `/v1`, the contract with the website) still run as usual in `quantlab/sweetvaluelab/`,
**and are to be handed over whole to the quant-trading project**, then deleted here. The platform touches it only at a few wiring points (`WIRING` in `tests/test_boundary.py`); don't add more.

## What to read first

**The repo is code-first** (Allen 2026-11-22): the code, the tests and the rules below are the whole documentation; no separate design docs are maintained.

| Where | What it covers |
|---|---|
| This file | The most important rules, the layout, how to run things |
| `.claude/rules/*.md` | Per-directory details, loaded automatically when you touch the matching files: `deploy.md` (how production is deployed, what is configured, what to do when something breaks), `grades.md` (grades: versions and publishing, the part to be handed over), `web.md` (console UI and internal API), `sql.md` (migrations), `point-in-time.md` (factors, models, engine, strategies), `research.md` (research) |
| Module docstrings and tests | How to use an interface, why it is done this way |
| GitHub issues | Work to do, design discussions. The early design docs (PRD, architecture, contracts, per-milestone plans, launch checklist) are archived as closed issues labelled "文档存档" (docs archive): `gh issue list --state closed --label 文档存档` |

- **Don't create new design docs.** Small changes go in the PR description; things to discuss go in an issue; rules to keep following go in `.claude/rules/` (rules and current state only, not history).
- `docs/…`, `deploy/….md`, "M2 doc section 4.1", "contract K7" mentioned in code comments all refer to those archived old docs. They are no longer updated; where they disagree with the code, the code wins.
  When you change that code, drop such a reference or replace it with a one-sentence explanation.

## Language (Allen, 2026-11-26; replaces the 11-18 "all Chinese" rule)

- Talk to Allen and teammates in **Chinese** (unless they write in English).
- **Everything written in the repo is English** from now on: UI text, CLI output, logs and error messages,
  comments and docstrings, docs, commit messages, PRs and issues.
- The repo has been translated: user-visible text (PR `chore/english-ui`), then comments, docstrings, tests, research
  notes and these rules. The only Chinese left on purpose is data that is already stored or published:
  `quantlab/sweetvaluelab/contracts/grades.py` (byte-exact contract); the existing `sql/` migrations (never edited);
  published values (`horizon` in `strategies/*/config.json`, the grade job's error texts that `/v1/runs` returns, the
  legacy golden samples); the research summary keys and values from `quantlab/research/grading.py` (`过线`, `护栏`,
  `两段都>0`, `是`/`否`, `正常`/`破了`), which saved evaluations and notebooks use as keys; `每日更新` in
  `quantlab/data/quality.py` (matches old manifests); and the GitHub label "文档存档". Images in notebooks keep their
  old Chinese labels until they are re-run. New code and text are English.
- Exception: `quantlab/sweetvaluelab/contracts/grades.py` is copied verbatim from the old project and is the contract
  with the website: never change a byte. `/v1` output and the published daily results files don't change either.

## Working with Allen

- **Reports lead with the conclusion**, then a few plain points; keep only the numbers that matter. Details and caveats wait until he asks (2026-11-19).
- **Reports on changes include the core code**: pull a few lines that carry the logic from the change (pseudocode if the code is too long), each with one sentence on what it does. Allen supervises the code (2026-11-19).
- **Build the framework first, optimize later.** If acceptance falls a little short and the cause is understood, note it and keep going; stop to ask only about things that affect the framework's direction, interfaces or production correctness (2026-11-20).
- Allen is new to ML: explain every ML step with a figure and a paragraph of plain words (2026-11-20).

## Teammates (2026-11-26)

This repo is also the team project for Allen's machine learning course. Teammates (not professional programmers) use Claude here to write strategies and change the engine. The person talking to you may be a teammate, not Allen:

- Use Chinese with teammates too, and also lead with the conclusion and include the core code. They are learning ML, so explain ML with figures and plain words as well.
- Teammates' machines: data is read-only (production's read-only entry point), and the database is the teammate account `qclab_member` (read only, plus writes to research and backtest results).
  Not being able to write is by design: **don't try to get around it** (don't look for other connection strings, don't connect to the bucket directly).
- A teammate's own data goes in `data/mine/` (`quantlab/data/mine.py`); register a strategy first with `ql new <name> "<display name>"` (`quantlab/engine/registry.py`),
  its code lives in `strategies/<name>/`, every `ql backtest` registers it in the database automatically, and it shows up on the console's strategy page.
- Teammates open branches and send PRs to `dev`; they don't push to `dev` or `main`; big changes to the `quantlab/` core start with an issue. Only Allen merges.
- The getting-started steps are in the README section "Getting started (new teammates, read this first)".

## The most important rules

1. **Read data only through `DataPortal`** (`quantlab/data/portal.py`). It carries "what time it is now" and returns only rows that were knowable then.
   Factors, models and algorithms must not call `Store.read` directly, nor open Parquet files themselves. The only exception is the side that writes data (ingest and updates in `quantlab/data/`).
   When an evaluation needs to see the future, use `DataPortal(store, as_of=None)`; such code may live only in `quantlab/research/`, the engine's evaluation part, and the grades' scores (`quantlab/sweetvaluelab/scores.py`).
2. **There is one copy of the data, the master is in the bucket, and only production code writes it** (2026-11-25). Local and production `data/` are both caches of the master: on open they check CURRENT,
   and a file is downloaded only when it is read (`quantlab/data/mirror.py`). Locally the default (`.env.dev`) reads through the production service's read-only entry point `/files`; no Google Cloud account is needed,
   and nothing can be written: building factor tables and rollbacks are refused; research run directories, backtests and models stay on the local machine. To change production data, change the code, merge it into `main`, and let production code do it.
   Connecting the local machine directly to the bucket (`gs://`, writable) is only for Allen in emergencies, with `.env.prod`.
   **There is only one database** (production qclab): locally the default is the teammate account `qclab_member` (can read, can write only research and backtest results, can't touch grades);
   only Cloud Run and Allen's `.env.prod` have the full-privilege `qclab_writer`.
3. **Explain interface changes in the PR.** There is no separate interface spec; the code and tests are the spec. Changing an existing function signature, deleting something, changing what a column means,
   or changing anything agreed with the website: write it out separately under "Risk" in the PR description, and Allen reviews it before merging. Additions only (new table, new column, new optional parameter): just do it.
4. **One thing per PR, done in order** (table → data → factors and research → UI); no more per-milestone directories. Database migrations only add new files,
   numbered on from the current highest; existing migration files are never changed.
5. **What is published never changes**: grades are published once per "date + version"; a correction uses a new version number. Daily results files are never changed once written either.
6. **`legends/` is read-only**: old projects, reference only; don't change it, don't `import` it, don't put it in git.
7. **UI uses only `web/src/design/`** (sweetvaluelab's Terminal design system, from quant-trading); don't invent another design spec.
   For a new component, first check whether Terminal has it; if not, build it from Terminal's tokens and atoms (Allen, 2026-11-20). `web/src/design-system.test.ts` checks this.

## Layout

```
quantlab/contracts/   contracts: table schemas, error types, output formats agreed with the website
quantlab/core/        settings, database, run records
quantlab/data/        storage kernel, point-in-time reads, calendar; FMP ingest, daily updates, checks
quantlab/testing/     fake data. All tests use it; factor tables are built with the real build_features
quantlab/factors/ models/ research/   factors, models, rulers
quantlab/engine/      QC-style algorithms, backtesting and trading
quantlab/outputs.py   daily results: one per day per live strategy (live = true in strategies/*/config.json), the platform's only output
quantlab/sweetvaluelab/  the website's grades: tiers, publishing, /v1, the contract with the website (to be handed to quant-trading, then deleted)
quantlab/api/         internal API /api, console /console, read-only data entry point /files
quantlab/jobs/        daily pipeline, cloud tasks
strategies/  research/  web/  sql/  tests/  scripts/
```

## Running

```bash
uv sync                                  # install dependencies (Python 3.12)
uv run ruff check && uv run pytest       # both must pass before a PR
uv run ql --help                         # CLI; each module mounts its own subcommands
uv run ql fixtures make ./data-dev       # make a fake data directory to look at
./scripts/dev.sh                         # local console: API + frontend, page at http://localhost:5173/console/
pnpm --dir web test                      # frontend tests (must pass if you touched web/; includes the design-rule checks)
```

- Tests don't depend on real data, the real FMP, or real cloud services. Data comes from the fixtures in `tests/conftest.py` (`store`, `fresh_store`, `portal`,
  `db`…); the cases deliberately set up in them are in `quantlab/testing/cases.py`.
- Tests that use the database: if the environment variable `QUANTLAB_TEST_DATABASE_URL` is set they use it, otherwise they start a temporary Postgres with the local `initdb`;
  with neither, those tests are skipped.
- Settings come in two layers: `.env.dev` (in git: the database's teammate account and the read-only data entry point, so the project works right after cloning) is the base, `.env` (not in git, your own values) overrides it,
  and environment variables in the terminal override the files (see `.env.example` for the variables). Environment variables and these files are read only in `quantlab/core/settings.py`;
  tests never read them; to swap the second-layer file use `QUANTLAB_ENV_FILE`. The production database connection string, the master token and the FMP key never go in `.env.dev`.

## Git

- `feature|fix|chore/<topic>` → `dev` → `main`. `main` is the code to go live; **the service is managed and released by Allen by hand in the Cloud Run console**
  (2026-11-21, `.claude/rules/deploy.md`); the repo has no automatic deployment config. Don't deploy from a local machine.
- One branch per thing, cut from `dev`, PR to `dev` (`gh pr create --base dev`: the default branch is `main`, so leaving it out sends the PR to production).
- The first section of a PR description is "Risk": what changed, which results or what in production it affects, how it was checked, how to roll it back.
- Merge `dev` into `main` only when Allen says so.
