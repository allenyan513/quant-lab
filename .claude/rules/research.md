---
paths:
  - "research/**"
---

# Research stages (`research/pNN-*`)

The learning path and status of every stage: `research/README.md` (Chinese). Conclusions: issue #85 (research notes), one `## Pn 结论（<path>）` section per stage. Code is written by Claude; **Allen reads and reviews it** — so scripts explain themselves.

| Stage | Folder | Status |
|---|---|---|
| P0–P5 (Kaggle annual data, method) | `p00-data-eda/` … `p05-backtest/` | done |
| P6–P9 (FMP monthly data, the real setting) | `p06-data/` … `p09-multi-factor-ml/` | done |
| P10 earnings drift (SUE works at $10B+) | `p10-earnings-drift/` | done |
| P11 analyst ratings (no effect in large caps) | `p11-analyst-ratings/` | done |
| P12 press-release tone (priced within two days) | `p12-press-releases/` | done |
| P13 = the `qf` framework itself (no folder) | `qf/`, `strategies/`, `ledger/` | in progress |
| P14 options implied volatility via IBKR (no effect) | `p14-options-iv/` | done |
| P15 a retail Finviz screen as a strategy (trails both benchmarks) | `p15-quality-growth-screen/` | done |

A new study is **P16**: `research/p16-<topic>/`, on a `feat/*` branch; add its row to `research/README.md` and its conclusion section to issue #85.

## How a stage is laid out and run

- Each stage is a folder of standalone scripts, run **from inside the folder**: `cd research/p10-earnings-drift && ../../.venv/bin/python final_test.py`.
- Each script's **full output is committed** next to it as `output_<script>.log`. Long downloads run as `caffeinate -i python -u download_x.py > output_download_x.log 2>&1` (the command is in the script's docstring). Rerun a script → commit its new log with the code change.
- Inputs and outputs live in `data/<stage>/` (gitignored: `data/p6/`, `data/p10/`, …); raw API caches in `data/fmp_cache/`, `data/edgar_cache/`. Never commit data.
- Script docstring, as in every stage: the file name and step number (`P14.3a`), the command, then `STEP 1 … STEP n` — what each step does and why. The output log prints the same `STEP n - ...` headers, so the log reads alongside the code.
- **Fix a signal's direction and the test BEFORE looking at results** (P14's docstring lists each signal's expected sign with its paper). A direction chosen after seeing the data is a new trial and must be said as one.

## Dependencies and data rules

- Stages may import each other's modules (P10 puts `p09-multi-factor-ml/` on `sys.path` for `backtest`, `walk_forward`) and may `import qf`. **`qf` never imports `research/`** (`framework.md`).
- From P15 on, prefer building on `qf` (`Context`, `study()`, `run_backtest`) over a fresh per-stage pipeline: it already enforces point-in-time data, the fake-cap reviews, the costs and the registry. A study run through `study()` / `run_backtest` lands in `registry/` automatically.
- The house rules the stages established — keep them in any new study:
  - point-in-time: a value is used only from the close at which it was known (SEC acceptance time, P10's day0 + 2 for announcements);
  - the universe includes delisted companies (survivorship bias, P6; P14 showed how large it gets);
  - sector-neutral Rank IC with Newey-West t (P8), next-month return as the label;
  - report results at all four sizes — all, and the rank tiers large (market-cap rank 1–500 each month), mid (501–1500), small (1501–3000), `qf/data/sizes.py` `TIERS` (10/28: ranks, so a tier does not widen as prices rise; P8–P12 used dollar floors $300M+ / $1B+ / $10B+, still in `CUTS`) — and since 2023. Allen's investable universe is **$10B+ long-only** (`--size $10B+`);
  - costs by size tier (P5); compare against both equal- and cap-weighted benchmarks (P10's benchmark trap);
  - exclude the hand-reviewed fake large caps (`qf/data/cap_reviews.csv`).
- **Fix data bugs at their source stage** and rerun downstream (design doc 10e: P6's quarter-end price), keeping the old output file when published results depend on it.

## Writing up

- Issue #85 records each stage's conclusion **as written at the time**; numbers are those after the P6 market-cap fix (10/26). Do not silently rewrite an old conclusion — add a dated note under it when later work changes the reading.
- Failed signals are written up as fully as working ones (P11, P12, P14): what was tested, the numbers, why it failed.
- `research/blog/`: chart scripts for the ligangyan.com series 《量化选股学习笔记》; they write images straight into `~/Github/ligangyan-com-2026/src/content/blog/_images/<slug>/`. Run `fix_bold.py <post.md>` before publishing (it moves the closing `**` before CJK punctuation — `**…。**汉字` → `**…**。汉字` — which CommonMark otherwise leaves unrendered).
