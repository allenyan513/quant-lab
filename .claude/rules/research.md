---
paths:
  - "research/**"
  - "quantlab/research/**"
---

# Research: `research/` (notebooks and scripts) and the tools in `quantlab/research/`

For the layout and existing studies see `research/README.md`; for how to use the tools read the docstring at the top of each module in `quantlab/research/`.

## Every study is written like this

- **Conclusion at the top**: the notebook's first cell (for scripts, the first paragraph of the README): one sentence on whether it worked, then two or three key numbers.
  Failures are written up too, and failed studies are kept (example: `03_paper_factors/li2025_intan/`).
- Write in plain English (2026-11-26). Allen is new to ML: before each step put a figure, then a short paragraph on what it does, e.g. what the model saw,
  how training avoids seeing the future, what it learned, why it won or lost.
- **Commit notebook outputs**, so the figures show on opening. Figures saved in `plots/` don't go in git; figures meant for people go in the notebook or `out/`.
- Register every study with `quantlab.research.experiments.study(name, params)`. Parameters are fixed before running, one configuration per run.

## Reading data and measuring results

- Read: `quantlab.research.read`, `quantlab.research.panel`. Here you may use `DataPortal(store, as_of=None)` to compute future returns,
  but **the part that computes factors and trains models may use only data visible at the time** (point-in-time reads, rolling training); otherwise the conclusion is void.
- Measure: `quantlab.research.grading` (the ruler). Don't write another set of metrics; whatever the ruler lacks gets added to `quantlab/research/` (with tests).
- Fama-French factors: `quantlab.research.ff`, for research and evaluation only, never in grades.

## Registration and data (2026-11-22)

- **Datasets for short-term research use `short_signal.dataset(store, horizon, first, features)`**: it reads the factor table's daily grid directly, the same numbers production scoring uses.
  Adding a feature = registering a factor in `quantlab/factors/`, then backfilling its history. **One-off heavy jobs like backfills are done locally** (Allen 2026-11-22: the service machine is small):
  `ql features build --grid D --from … --to … --stage data/stage/features` computes everything first (one file per year, doesn't touch the bucket or take the lock; rerunning after an interruption resumes),
  then `ql features push data/stage/features` uploads it in one go (takes the pipeline lock, one data version; avoid 17:00–22:30 ET). For a few days, just use `--date`.
  `build_dataset` (the prototype) is kept only so notebooks 5–7 can be reproduced.
- The monthly grid = the daily grid's rows on the first day of each month, included automatically when the daily grid is written; it isn't built separately.
- `study()` is connected to the production database (by default the teammate account, which can write study registrations): it registers every time; the run directory stays only on the local machine when the master is the read-only entry point, and is uploaded to the bucket when connected to the bucket directly.
  **For trial runs use `register=False`**; run it for real once settled.
  Figures written after leaving the `with`: `run.upload()`.
- **The name decides which strategy it belongs to in the console**: the `studies` prefixes of each strategy in `quantlab/sweetvaluelab/products.py` (`short_` is the short-term signal;
  `single_factor`, `long_model`, `baseline`, `ml_lgbm_`, `lab_` are long-term grades). Name a new direction with a prefix; ones that match nothing appear under the "Factors" page.
- Ablation (`ql lab ablate`) is registered as a study named `lab_ablate`; it supports only monthly horizons; the short-term signal (7 trading days) has no ablation tool yet.
- Backtests (`ql backtest`) are registered in the database and uploaded to the bucket when done, visible on the console's backtests page.

## Mining factors from papers (`research/03_paper_factors/<author year_factor>/`)

Paper → `paper.yaml` (the paper's formulas, rules, the results the authors report, plus every change we make) → code (the real implementation + a dumb method that shares no computation,
each checking the other's answers) → backtest (look both inside the paper's sample period and after it) → README with the conclusion.
