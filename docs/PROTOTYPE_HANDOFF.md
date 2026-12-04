# T0.0 — Prototype preservation and handoff

This is the handoff for the historical news/RL prototype, not acceptance of the
formal research pipeline. Target branch: `feature/news-price-baseline` in
`allenyan513/quant-lab`. Its parent is the original reviewed dev snapshot
`994ae3edb21d34ac62a34fcf5a5c1b67ef938583`; main/dev are not changed by this task.

## What is preserved

- New research modules under `quantlab/research/`, their six test files, the
  updated development plan, research notes and cumulative PDF generator.
- Full aggregate prediction/trading/turnover/inner-validation results in
  `research/04_news_rl/out/`.
- `research/04_news_rl/archive/manifest.json`: source revision, runtime versions,
  run inventory locations and explicit reproduction limitations.
- Exact upstream StockNet manifest for all 2,094 selected public source files,
  including Git blob hashes. No private source, credentials or raw prices/posts.
- Inventories of all 482 detailed artifacts across four canonical runs: relative
  paths, SHA-256 hashes and sizes. Small configuration/results/selection/verification
  metadata are copied into the archive alongside the inventories.
- Sixteen hash-verified historical source versions, stored as inert `.txt` files.
  Versions for the first trading trial's original `policy_gradient.py` and
  `trading_env.py` were not available. Their original hashes are retained and the
  missing snapshots are disclosed; no replacement is presented as the original.

The original detailed runs remain in this machine's ignored `data/runs/` tree.
The inventories let a recipient verify an authorized copy or distinguish a fresh
numerical reproduction from those exact original bytes. They are not a download
link to detailed artifacts. The original PDFs remain local; they can be rebuilt
once data/runs and portable report dependencies/fonts are prepared in T0.5.

## Fresh-clone checklist (second machine)

```bash
git clone --branch feature/news-price-baseline --single-branch \
  https://github.com/allenyan513/quant-lab.git
cd quant-lab
uv sync --frozen
uv run pytest -q \
  tests/research/test_news_signal.py \
  tests/research/test_news_sources.py \
  tests/research/test_public_stocknet.py \
  tests/research/test_trading_env.py \
  tests/research/test_turnover_experiment.py \
  tests/research/test_inner_validation.py
uv run pytest -q
```

The prototype tests use invented data and do not need StockNet or production
credentials. Root pytest fixtures require the declared application dependencies.
The full suite also needs temporary/local Postgres for its database cases; record
skips explicitly rather than treating skipped database tests as passed.

After the environment works, real-data reproduction uses the public pinned
subset. This is a network operation and not part of the synthetic test command:

```bash
uv run python -m quantlab.research.public_stocknet fetch \
  --output data/mine/public_stocknet_v1
uv run python -m quantlab.research.public_stocknet run \
  --data data/mine/public_stocknet_v1 \
  --output data/runs/stocknet_development_001_verified
uv run python -m quantlab.research.trading_experiment \
  --data data/mine/public_stocknet_v1 \
  --supervised data/runs/stocknet_development_001_verified \
  --output data/runs/trading_development_001_verified
uv run python -m quantlab.research.turnover_experiment \
  --data data/mine/public_stocknet_v1 \
  --supervised data/runs/stocknet_development_001_verified \
  --output data/runs/turnover_development_002
uv run python -m quantlab.research.inner_validation \
  --data data/mine/public_stocknet_v1 \
  --prior data/runs/turnover_development_002 \
  --output data/runs/inner_validation_development_003
```

Use those canonical names only in a new clone where they do not exist. Existing
runs refuse overwrite. New timestamps, config git IDs, source hashes and a new
fetch manifest will differ from the originals. Compare numeric diagnostics and
policy weights where settings are identical; do not expect inventory SHA equality
for a regenerated run. Run the original verifiers on exact archived artifacts,
or use them on regenerated canonical runs with their new metadata/snapshots.

In the current checkout the prototype audits run as:

```bash
uv run python research/04_news_rl/verify_turnover.py
uv run python research/04_news_rl/verify_inner_validation.py
uv run python research/04_news_rl/build_report.py --output /absolute/path/Quant_Lab_Results.pdf
```

ReportLab is not yet in the project's lockfile and the report currently references
macOS Arial font paths. Portable report setup belongs to T0.5. Do not claim that
`uv sync --frozen` alone is sufficient for PDF generation on another OS.

## Verification and acceptance status

**Publication verified:** the prototype archive was committed to GitHub as
[`f84c296b584c6ed0d5dc53511447f4cce82f5fc1`](https://github.com/allenyan513/quant-lab/commit/f84c296b584c6ed0d5dc53511447f4cce82f5fc1)
on `feature/news-price-baseline`. GitHub's returned tree hash,
`485f105c2e61a4b366f33bfeed4ca14bd993d769`, exactly matches the reviewed local tree.
The local branch was synchronized to the exact remote commit object and verified
by SHA. This receipt refers to the archive commit; later documentation-only
handoff commits may be on top of it.

**Fresh same-machine clone:** a separate clone at that exact archive commit
passed all 61 isolated checks using the available Python runtime, with isolated
imports confirmed to come from the clone and no original `data/` directory. Its
historical source snapshots also passed hash verification. This is **not** a
second computer, a fresh dependency installation or a full pytest pass.

The 61 isolated unittest checks and both artifact audits pass locally. Compilation,
Git whitespace checks, archive/source hashes and exclusion checks are recorded in
the task handoff. These checks do **not** establish full pytest acceptance.

The requested pytest command was attempted and failed before collection because
pytest is unavailable. PyArrow, DuckDB, HTTPX, Psycopg and other application
packages are also missing; `uv` is absent and terminal DNS cannot reach GitHub.
The connected GitHub API can access this repository and confirms push permission.
The repository's existing CI runs on PRs into main only, so publishing a feature
branch does not automatically run CI. No PR is opened or merged by this task.

**T0.0 remains partially complete until a real second-machine clone installs the
locked dependencies and passes the required pytest checks.** A fresh local clone
on the same computer, if checked, is identified as a same-machine check only.
T0.5 is the next prerequisite for resolving the environment and portable reports.

The final-year data was not downloaded or evaluated. This is an unregistered
prototype archive, not formal research evidence. No production schema, daily job,
published model or core broker file was changed for preservation.
