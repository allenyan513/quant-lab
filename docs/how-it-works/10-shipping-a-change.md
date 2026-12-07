# Shipping a change

A change reaches production in two hops: your pull request into `dev`, then the owner's release from `dev` into `main`, which the cloud picks up by itself. This page shows the path, the checks on the way, and the rules that keep each step safe.

## The path

```mermaid
flowchart LR
    B["Your branch<br/>feature/…"] -->|"PR, checked<br/>on your machine"| D[dev]
    D -->|"release PR<br/>CI runs"| M[main]
    M --> CR["Cloud Run<br/>builds a new revision"]
    M -->|"if web/ changed"| W["Cloudflare Worker<br/>rebuilds the site"]
    M --> S["Next scheduled run<br/>uses the new code"]
```

| Step | Who | What |
|---|---|---|
| Branch | You | `feature/<topic>`, `fix/<topic>` or `chore/<topic>`, from `dev` |
| Pull request into `dev` | You open it, Allen merges it | Run the checks on your machine first: CI doesn't run here |
| Release: `dev` into `main` | Allen | A PR from `dev` to `main`; CI runs the full tests on it |
| Deploy | Automatic | Cloud Run builds a new revision from `main`; the Worker rebuilds when `web/` changed |

`main` is production. Never push to `dev` or `main` directly, and never deploy from a laptop.

## Branch from dev

```bash
git switch dev && git pull
git switch -c feature/my-topic
```

## One thing per pull request, in order

A pull request does one thing. A feature that spans layers is split into pull requests in this order, each merged before the next:

```mermaid
flowchart LR
    T["Table<br/>(sql/)"] --> DA["Data<br/>(quantlab/data/)"] --> F["Features, research<br/>(quantlab/features/, research/)"] --> U["UI<br/>(web/)"]
```

Each layer only uses what the one before it already shipped, so every merge leaves `dev` working.

## Check on your machine

Tests run in three places, each a little wider than the last. Nothing runs the whole suite until the release.

| When | What runs | Time |
|---|---|---|
| While writing | The fast tests of the area you are changing: `uv run pytest tests/engine -m "not slow"` | seconds |
| Before the pull request | `./scripts/check.sh`: ruff, the file rules, the fast tests of every area the branch changed, `tsc` + `vitest` if `web/` or `docs/` changed | about 25 s for one area; about 1.5 min when a shared part changed |
| At the release (`dev` → `main`) | CI: everything, slow tests and the database included | about 10 min |

```bash
uv run pytest tests/engine -m "not slow"   # while writing
./scripts/check.sh                         # before the pull request; --all for every fast test
```

`check.sh` must pass before you open the pull request: nobody else runs anything for a PR into `dev`. **With Claude Code it runs by itself**: a hook (`.claude/hooks/pre-pr.sh`, set in `.claude/settings.json`) runs it before `gh pr create` and blocks the pull request when it fails, showing Claude what failed. It checks the checkout the command runs in, so a pull request opened from a git worktree is checked there, not in the project root. A commit that already passed is not checked again. Before that, the same hook checks the pull request itself (`scripts/check_pr.py`): `--base dev`, a `feature|fix|chore/` branch, a body that starts with Risk, the branch pushed and not already merged, and a line in the body when the branch changes the result file format, a budget, an API sample or a migration.

- **Areas.** `scripts/check.sh` maps the changed paths to test folders: `quantlab/engine/` and `strategies/` to `tests/engine`, `quantlab/api/` and `web/` to `tests/web`, `quantlab/data/` to `tests/data` and `tests/core`, and so on. A change to a shared part (the table schemas `quantlab/data/schemas.py`, the error types `quantlab/core/errors.py`, `quantlab/testing/`, `pyproject.toml`) or a path the map doesn't know runs every fast test. The guards in `tests/test_*.py` always run; among them `tests/test_point_in_time.py` (features, models and strategies read data only through `DataPortal`) `tests/test_repo_files.py` (nothing imports `legends/`, no data files in git), `tests/test_console_light.py` (the console loads no data library when it starts), `tests/test_settings_and_threads.py` (settings read only in `settings.py`; shared things built under a lock) and `tests/test_contracts.py` (table columns only appended, trading switches off, English text, documented settings exist).
- **File rules.** `scripts/check_files.py` looks at which files the branch changed: an existing migration edited, renamed or deleted, a new one numbered wrong, a teammate grant outside its guard, a migration that loses data without an `-- Irreversible:` line, or a change inside `web/src/design/` stops the check. The release CI runs it again against `main`.
- **Slow tests.** A test of 2 s or more is marked `@pytest.mark.slow` (end-to-end runs of the daily update, long backtests): `check.sh` skips it and the release runs it. A guard against a past mistake that is slow anyway (the point-in-time truncation tests, the console's module budget) is marked `@pytest.mark.guard` and runs every time. In CI, a test with neither mark that takes over 6 s fails, so the fast tests stay fast.
- **Release guards.** Among the slow tests, a few run only at the release because they replay whole days: one bad stock's data never stops the daily update (`tests/data/test_one_bad_stock.py`), and every strategy folder runs on the fake data, trades or emits, and gives the same files when the data after its last day is cut off (`tests/engine/test_every_strategy.py`). The console's budget per endpoint (SQL statements, memory, bucket downloads; `tests/web/test_endpoint_budget.py`, budgets in `tests/perf_budget.json`) is a guard and runs every time. In CI a skipped test fails the run (`QUANTLAB_NO_SKIPS`), so the database guards can't pass by being skipped.
- **More release guards.**
  - **Backtest budget.** A fixed backtest on the fake data stays within its budget of reads, rows read and peak memory (`tests/engine/test_backtest_budget.py`, `"backtests"` in `tests/perf_budget.json`).
  - **Golden results.** Every strategy with outputs on gives the same trades, insights and main statistics as its file in `tests/engine/golden/`. When a change is meant to move them, `UPDATE_GOLDEN=1 uv run pytest tests/engine/test_golden.py` rewrites the files, and the pull request says why (`check_pr.py` asks).
  - **No dev dependencies.** The release CI runs the tests without the dev dependencies, because production installs none, so a package only the dev group brings fails there as it would online. Tests that need one (charts with matplotlib, training with lightgbm) are marked `@pytest.mark.laptop` and run after, with them.
  - **What a page opens on has data** (`tests/web/test_defaults.py`).
  - **The tests leave `git status` as they found it** (`QUANTLAB_CLEAN_TREE`).

- **Tests never use real data, FMP or cloud services.** They run on fake data (`quantlab/testing/fixtures.py` makes 80 fake companies; `quantlab/testing/cases.py` holds hand-made cases such as a late statement or a ticker change) and the fixtures in `tests/conftest.py`. `tests/conftest.py` sets `QUANTLAB_ENV_FILE` to empty before anything else, so no `.env` file is read and no test can reach the online database or bucket.
- **Tests that need a database** use `QUANTLAB_TEST_DATABASE_URL` if set, otherwise start a temporary Postgres with your local `initdb`, with every migration run. With neither, those tests are skipped.
- `pnpm --dir web test` runs the website's tests, including the design-system test (below).

## Open the pull request

```bash
gh pr create --base dev
```

The default branch on GitHub is `main`, so `--base dev` matters. The description starts with **Risk**:

| Part of "Risk" | Says |
|---|---|
| What changed | In a sentence or two |
| What it affects | Which tables, pages, strategies or result files |
| How it was checked | For a PR into `dev`: `./scripts/check.sh` (its last line), plus anything you tried by hand |
| How to roll back | Revert the PR; or what else is needed (a migration can't simply be reverted) |

Interface changes are spelled out under "Risk" for Allen's review: a changed signature, something deleted, a column that now means something else, the result file format, anything agreed with the website. Pure additions (a new table, a column, an optional parameter) just need a line.

## Migrations

```mermaid
flowchart LR
    A["Add sql/NNN_name.sql<br/>(highest number + 1)"] --> P[PR into dev]
    P --> R["Before the release:<br/>owner runs ql admin db migrate"]
    R --> M[Merge dev into main]
```

Database tables change only through numbered files in `sql/`:

- **Only add new files.** Never edit a migration that exists, not even a typo: the production database records which numbers ran (`schema_migrations`), so an edited file never runs again. To change a table, add another migration.
- **Number it one above the highest** in `sql/`, and don't renumber old ones: a renumbered file would run twice.
- **Say when data is lost.** A migration that drops a table or a column, or deletes rows, has a comment line `-- Irreversible: what is lost`, and the PR repeats it under Risk.
- `check.sh` checks all of these (`scripts/check_files.py`).
- **The owner runs them by hand, before merging the release** that needs them. The service never migrates when it starts.

```bash
QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin db status    # which numbers haven't run
QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin db migrate   # run them, all in one transaction
```

`migrate` in `quantlab/core/db.py` runs every number with no record yet (not just those above the highest), all in one transaction under a lock. Prefer migrations that only add (a table, a column), so the code still running keeps working while the migration runs ahead of the release. If a migration is forgotten, the new code fails where it needs it, and the 21:30 watchdog sends an alert that lists the numbers not run.

A table teammates must write to needs its own grant in the migration, guarded so it also runs in the tests' database: [Accounts and permissions](9-accounts-and-permissions.md#two-database-accounts).

## How a merge reaches production

- **Cloud Run** is managed by the owner in the Google Cloud console; the repo holds no deploy configuration for it. The console's continuous deployment builds a new revision from `main` after a merge (which paths trigger a build is set in the console). The image is built from `Dockerfile` and holds the Python code, `strategies/` and `sql/`, but no website and no `.env` file.
- **The Cloudflare Worker** is connected to the repo and rebuilds when `web/` changes on `main` (`pnpm run build:cf` in `web/`).
- **The daily pipeline** picks up the new code at its next call. Releases are merged during the day: the first call is at 17:00 US Eastern, and the service should be on the new revision by then.
- **Strategies** listed on the online dashboard are the folders on `main`: a new strategy appears there once merged.

Rolling back code is choosing the previous revision in the Cloud Run console. Rolling back data is a separate step: [The daily pipeline](4-daily-pipeline.md#reruns-and-backfills-owner-only).

## What CI runs, and when

```mermaid
flowchart TB
    PR["PR into main<br/>(the dev → main release)"] --> PY["Python job: uv sync, ruff check,<br/>every test with a Postgres 16 container"]
    PR --> WEB["Web job: pnpm install,<br/>pnpm test, pnpm build"]
```

`.github/workflows/ci.yml` runs only on pull requests into `main`, so once per release. Pull requests into `dev` don't run CI, to save GitHub Actions minutes; that is why `check.sh` is required. This is the only place the slow tests run, and where an unmarked test over 6 s fails. CI uses no secrets and no real data, only fake data and a throwaway database.

## The web UI uses only the design system

The website and dashboard are built from `web/src/design/`, a copy of the Terminal design system: its components (`Panel`, `Kpi`, `TabStrip`…) and its tokens (`var(--…)`). Don't edit that folder; build anything missing from its tokens and atoms in `web/src/components/`.

`web/src/design-system.test.ts` fails a page, outside `web/src/design/`, that:

| Rule | Why |
|---|---|
| Uses a dark theme | Terminal is light only |
| Writes a hex colour | Colours come only from the tokens |
| Centres a container by hand (`margin: 0 auto` with a fixed width) | Use `PageSection` |
| Uses `clamp()` | Spacing and font sizes come from tokens |
| Defines a token (`--name: value`) | The tokens are defined only in the design system |
| Uses a width other than `--w-page` or `--w-measure` | Two widths: the full page, and a reading width |

## The docs stay true

These pages live in `docs/` and are checked by `tests/test_docs.py`, which runs with the rest of `pytest`. It fails when a page:

- names a repo path in `code` that doesn't exist (`quantlab/…`, `tests/…`, `web/…`, `sql/…`);
- shows a `ql` command, in a bash block, that doesn't parse: an unknown subcommand or option, or with no `<placeholder>`, a command `ql` would reject;
- imports a name from `quantlab` in a python block that doesn't exist;
- links to a page or a heading that doesn't exist, or links to a repo file (the repo is private; files are named in `code`, not linked);
- has a mermaid block that doesn't name a diagram type, or not exactly one `#` title;
- prints the database password or the read token from `.env` (the repository is public).

So a pull request that renames a file, a command or a function fixes the pages that mention it in the same pull request. `web/src/docs/content.test.ts` checks the other half: each page gets one address on the site and links between pages resolve.

## Where it lives in the code

| File | What is there |
|---|---|
| `CLAUDE.md` | The rules every change follows, in short |
| `.github/workflows/ci.yml` | What CI runs, and only on PRs into `main` |
| `tests/conftest.py` | Shared fixtures; no `.env`, no online services |
| `quantlab/testing/fixtures.py` | The fake data |
| `quantlab/testing/cases.py` | Hand-made data cases for tests |
| `quantlab/core/db.py` | Migrations: which ran, running the rest |
| `sql/` | The migrations themselves |
| `Dockerfile` | What goes into the Cloud Run image |
| `web/wrangler.jsonc` | The Worker's build and domain |
| `web/src/design-system.test.ts` | The design-system rules |
| `tests/test_docs.py` | The docs-truth test |
