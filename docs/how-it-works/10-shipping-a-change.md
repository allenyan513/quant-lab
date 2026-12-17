# Shipping a change

A change reaches production in two hops: your pull request into `dev`, then the owner's release from `dev` into `main`, which the cloud picks up by itself. This page shows the path, the checks on the way, and the rules that keep each step safe.

## The path

```mermaid
flowchart LR
    B["Your branch<br/>feature/…"] -->|"PR: check.sh on your machine,<br/>then CI"| D[dev]
    D -->|"release PR<br/>CI again"| M[main]
    M --> CR["Cloud Run<br/>builds a new revision"]
    M --> S["Next scheduled run<br/>uses the new code"]
```

| Step | Who | What |
|---|---|---|
| Branch | You | `feature/<topic>`, `fix/<topic>` or `chore/<topic>`, from `dev` |
| Pull request into `dev` | You open it, Allen merges it | Run `check.sh` on your machine first; CI then runs every test on the PR |
| Release: `dev` into `main` | Allen | A PR from `dev` to `main`; CI runs every test again |
| Deploy | Automatic | Cloud Run builds a new revision from `main` |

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
    T["Table<br/>(quantlab/data/schemas.py)"] --> DA["Data<br/>(quantlab/data/)"] --> F["Features, research<br/>(quantlab/features/, research/)"]
```

Each layer only uses what the one before it already shipped, so every merge leaves `dev` working.

## Check on your machine

Tests run in three places, each a little wider than the last. Only CI runs the whole suite.

| When | What runs | Time |
|---|---|---|
| While writing | The fast tests of the area you are changing: `uv run pytest tests/engine -m "not slow"` | seconds |
| Before the pull request | `./scripts/check.sh`: ruff, the fast tests of every area the branch changed | about 25 s for one area; about 1.5 min when a shared part changed |
| On the pull request (into `dev`, and again at the release into `main`) | CI: everything, slow tests included | about 10 min |

```bash
uv run pytest tests/engine -m "not slow"   # while writing
./scripts/check.sh                         # before the pull request; --all for every fast test
```

`check.sh` must pass before you open the pull request: it finds in seconds what CI would find in minutes. **With Claude Code it runs by itself**: a hook (`.claude/hooks/pre-pr.sh`, set in `.claude/settings.json`) runs it before `gh pr create` and blocks the pull request when it fails, showing Claude what failed. It checks the checkout the command runs in, so a pull request opened from a git worktree is checked there, not in the project root. A commit that already passed is not checked again. Before that, the same hook checks the pull request itself (`scripts/check_pr.py`): `--base dev`, a `feature|fix|chore/` branch, a body that starts with Risk, the branch pushed and not already merged, and a line in the body when the branch changes the result file format, a budget or the golden results.

- **Areas.** `scripts/check.sh` maps the changed paths to test folders: `quantlab/engine/` and `strategies/` to `tests/engine`, `quantlab/cloud/` to `tests/data` and `tests/jobs`, `quantlab/data/` to `tests/data` and `tests/core`, and so on. A change to a shared part (the table schemas `quantlab/data/schemas.py`, the error types `quantlab/core/errors.py`, `quantlab/testing/`, `pyproject.toml`) or a path the map doesn't know runs every fast test. The guards in `tests/test_*.py` always run; among them `tests/test_point_in_time.py` (features, models and strategies read data only through `DataPortal`) `tests/test_repo_files.py` (nothing imports `legends/`, no data files in git), `tests/test_console_light.py` (the service loads no data library when it starts), `tests/test_cloud_optional.py` (only `quantlab/cloud/` needs the `cloud` extra), `tests/test_settings_and_threads.py` (settings read only in `settings.py`; shared things built under a lock) and `tests/test_contracts.py` (table columns only appended, trading switches off, English text, documented settings exist).
- **Slow tests.** A test of 2 s or more is marked `@pytest.mark.slow` (end-to-end runs of the daily update, long backtests): `check.sh` skips it and CI runs it. A guard against a past mistake that is slow anyway (the point-in-time truncation tests) is marked `@pytest.mark.guard` and runs every time. In CI, a test with neither mark that takes over 6 s fails, so the fast tests stay fast.
- **Guards in CI.** Among the slow tests, a few run only in CI because they replay whole days: one bad stock's data never stops the daily update (`tests/data/test_one_bad_stock.py`), and every strategy folder runs on the fake data, trades or emits, and gives the same files when the data after its last day is cut off (`tests/engine/test_every_strategy.py`). In CI a skipped test fails the run (`QUANTLAB_NO_SKIPS`), so no guard can pass by being skipped.
- **More guards in CI.**
  - **Backtest budget.** A fixed backtest on the fake data stays within its budget of reads, rows read and peak memory (`tests/engine/test_backtest_budget.py`, `"backtests"` in `tests/perf_budget.json`).
  - **Golden results.** Every strategy with outputs on gives the same trades, insights and main statistics as its file in `tests/engine/golden/`. When a change is meant to move them, `UPDATE_GOLDEN=1 uv run pytest tests/engine/test_golden.py` rewrites the files, and the pull request says why (`check_pr.py` asks).
  - **No dev dependencies.** CI runs the tests without the dev dependencies (with the `cloud` extra, as the service's image has), because production installs none, so a package only the dev group brings fails there as it would online. Tests that need one (charts with matplotlib, training with lightgbm) are marked `@pytest.mark.laptop` and run after, with them.
  - **The tests leave `git status` as they found it** (`QUANTLAB_CLEAN_TREE`).

- **Tests never use real data, FMP or cloud services.** They run on fake data (`quantlab/testing/fixtures.py` makes 80 fake companies; `quantlab/testing/cases.py` holds hand-made cases such as a late statement or a ticker change) and the fixtures in `tests/conftest.py`. `tests/conftest.py` sets `QUANTLAB_ENV_FILE` to empty before anything else, so no `.env` file is read and no test can reach FMP or a bucket.

## Open the pull request

```bash
gh pr create --base dev
```

The default branch on GitHub is `main`, so `--base dev` matters. The description starts with **Risk**:

| Part of "Risk" | Says |
|---|---|
| What changed | In a sentence or two |
| What it affects | Which tables, commands, strategies or result files |
| How it was checked | `./scripts/check.sh` (its last line), plus anything you tried by hand |
| How to roll back | Revert the PR; or what else is needed (data written in a new format, a setting to change back) |

Interface changes are spelled out under "Risk" for Allen's review: a changed signature, something deleted, a column that now means something else, the result file format, anything agreed with readers of the result files. Pure additions (a new table, a column, an optional parameter) just need a line.

## How a merge reaches the owner's cloud deployment

- **Cloud Run** is managed by the owner in the Google Cloud console; the repo holds no deploy configuration for it. The console's continuous deployment builds a new revision from `main` after a merge (which paths trigger a build is set in the console). The image is built from `Dockerfile` and holds the Python code and `strategies/` with the `cloud` extra, but no `.env` file. More: [Deploying to Google Cloud](9-cloud-deployment.md).
- **The daily pipeline** picks up the new code at its next call. Releases are merged during the day: the first call is at 17:00 US Eastern, and the service should be on the new revision by then.
- **Strategies** the daily pipeline runs are the folders on `main`: a new strategy runs there once merged.

Rolling back code is choosing the previous revision in the Cloud Run console. Rolling back data is a separate step: [The daily pipeline](4-daily-pipeline.md#reruns-and-backfills).

## What CI runs, and when

```mermaid
flowchart TB
    PR["PR into dev or main<br/>(from a branch or a fork)"] --> PY["Python job: uv sync, ruff check,<br/>every test"]
```

`.github/workflows/ci.yml` runs on every pull request into `dev` or `main`, from a branch or a fork (standard runners are free for public repositories). `check.sh` still comes first, on your machine: it takes seconds where CI takes minutes. This is the only place the slow tests run, and where an unmarked test over 6 s fails. CI uses no secrets and no real data, only fake data.

## The docs stay true

These pages live in `docs/` and are checked by `tests/test_docs.py`, which runs with the rest of `pytest`. It fails when a page:

- names a repo path in `code` that doesn't exist (`quantlab/…`, `tests/…`, `docs/…`);
- shows a `ql` command, in a bash block, that doesn't parse: an unknown subcommand or option, or with no `<placeholder>`, a command `ql` would reject;
- imports a name from `quantlab` in a python block that doesn't exist;
- links to a page or a heading that doesn't exist, or links to a repo file (files are named in `code`, not linked);
- has a mermaid block that doesn't name a diagram type, or not exactly one `#` title;
- prints a key or token from `.env` (the repository is public).

So a pull request that renames a file, a command or a function fixes the pages that mention it in the same pull request.

## Where it lives in the code

| File | What is there |
|---|---|
| `CLAUDE.md` | The rules every change follows, in short |
| `.github/workflows/ci.yml` | What CI runs, on every PR into `dev` or `main` |
| `tests/conftest.py` | Shared fixtures; no `.env`, no online services |
| `quantlab/testing/fixtures.py` | The fake data |
| `quantlab/testing/cases.py` | Hand-made data cases for tests |
| `Dockerfile` | What goes into the Cloud Run image |
| `tests/test_docs.py` | The docs-truth test |
