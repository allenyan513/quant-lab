---
paths:
  - "qf/data/**"
  - "qf/calendar.py"
  - "qf/paths.py"
---

# The data layer (`qf/data/`)

Design: issue #83 (the qf design) section 4 (datasets, `Context`) and 9–10e (the monthly update, the September replay, fake market caps, P6's quarter-end price fix).

## The one rule

At a decision made at the close of session `as_of`, a strategy sees a row only if **`row[known] <= as_of`**. No exceptions.

- `known` is always a **session date** (the close at which the row can first be used), never a raw timestamp. Each importer / updater converts its source's timestamp into one:
  - prices: that day's close;
  - statements: the first close after the SEC acceptance time (accepted after 16:00 → next session);
  - earnings: day0 = first session on/after the announcement date; `known` = close of **day0 + 2 sessions** (this with `<=` is exactly P10's rule);
  - month-end panel fields: the month-end session.
- **The data layer stands alone**: `qf/data/`, `qf/calendar.py` and `qf/paths.py` import nothing else of `qf` (`tests/test_boundaries.py`), so the point-in-time rule cannot come to depend on a strategy, the engine or the api.
- The filter lives in `Context` (`context.py`) once. Do not add a second copy elsewhere, and do not add a `Context` method that skips it.
- `visible=False` datasets (`delistings`, `p6_legacy`, `french`, `etf_daily`) are for the simulator and analysis only; `Data(engine=True)` can read them, a `Context` always refuses them. Future returns are computed in `qf/research/labels.py`, never exposed through `Context`.

## Datasets (`schema.py`)

`calendar`, `securities`, `listings`, `prices_daily`, `monthly`, `statements`, `earnings` (visible); `delistings`, `p6_legacy`, `french`, `etf_daily` (simulator / analysis only). Key, `known` column, visibility and a one-line doc for each are in `schema.DATASETS` — the single authority.

- **`sid`, never ticker**, identifies a company: the CIK, or `SYM-<ticker>` when there is none. Tickers change and get reused; `listings` maps sid → the ticker that carried it each month.
- `securities` holds **today's** name / sector / exchange (FMP has no history). Do not treat sector as point-in-time.
- **Adding a dataset** (news tone, 13F, insiders…): add a `Dataset(...)` to `schema.py` with its key, its `known` rule and `visible`, write it with `DataStore.write` (which checks the key and the `known` column), and add a boundary case to `tests/test_context_pit.py`. `tests/test_lookahead.py` then covers it. Strategies need no framework change to read it via `ctx.latest` / `ctx.history`.

## Where the data comes from

- **`qf data import`** (`importers/quant_stock_selection.py`, ~20 s): builds `data/qf/` from the research outputs in `data/p6/`, `data/p10/`, the FMP price cache and P7's French factors. The raw caches are never modified.
- **`qf data update`** (`update.py`, **every trading day after 18:00 ET**, ~30 min at `--rate 250`): the FMP increment — companies, prices, calendar, earnings, statements, delistings, and on the run that first covers a month end, that month's caps, panel and factors. The step list is in its docstring; each step mirrors a P6 / P10 rule. Behaviours to keep:
  - It **snapshots `data/qf/` first** (`backup.py`, an APFS clone in `data/qf_backup/`, last 10 kept), then **writes into a clone and swaps it in whole** (`backup.staged`): a reader never sees half an update, and a failed update leaves `data/qf/` untouched.
  - The default `--through` is `final_day()`: today after 18:00 ET, else yesterday. Each run fetches the last `HEAL` (5) sessions again and replaces them, so a close FMP corrects the next day heals.
  - The web follows the store: when its version changes, the next api request loads a fresh `Data` (not while a job is queued or running).
  - A new dividend re-bases FMP's whole adjusted history: the stored series is **rescaled at the overlap day**, and returns are only computed inside one fetched series.
  - A ticker change is only accepted when the company's old ticker has stopped trading — preferreds / baby bonds / units share the parent's CIK (AT&T's TBB, Southern's SOJF; 134 companies were mis-swapped once). The screener is not proof: it left GOOGL out on 2026-10-27, so `confirm_renames` also asks for the old ticker's prices and keeps it if it still trades (GOOGL / GOOG, CENTA / CENT).
  - New companies are filtered like P6: no SPAC shells, no names with warrant / preferred / units / notes.
  - Statements are fetched only for companies that announced after their newest stored quarter (or are 4 months overdue — those at most once a week, `OVERDUE_EVERY`, recorded in the store's `update_state.json`); **a stored period keeps its first-seen numbers** (no restatement overwrites — that is what point-in-time means).
  - TTM fundamentals and the 18 factors come from `fundamentals.py`, the same code the importer used, so history and new months agree.
  - The stored `size_group` keeps P6's dollar groups (`SIZE_GROUPS`) so every month uses one scheme; the size tiers the research and the pages use are ranks, `sizes.py` (each month end logs where they end).
- **FMP** (`fmp.py`): the plan has **no bulk endpoints** (`eod-bulk`, `batch-quote` return 402), so prices and caps are per-company (~4k price requests a day, plus statements in earnings season). Default `--rate 120`/min because the plan's **300/min quota is shared with the rest of the business** (README: 额度和业务共用). Do not raise the default; the evening run passes `--rate 250` (Allen, 2026-10-27). Responses are cached under `data/qf_cache/fmp/`.
- **`QF_DATA_DIR`** moves the store; `qf.data.update.truncate` cuts a copy back to a date for replay checks (the September replay in design doc 10c).

## Market caps: hand-reviewed, never an automatic rule

P6's caps and FMP's own history are both wrong for some companies (later share counts, split-adjusted prices, a preferred's price taken as the common's — DGLY showed $170B). No rule separates them from real companies cleanly (five were tried, design doc 10d), so **verdicts are hand-made** in `qf/data/cap_reviews.csv` (in git):

- `wrong` → `eligible = False` in that range (only under `universe="qf"`; `p6` is untouched so P10.5's reproduction holds).
- `real` → the share-count check stops flagging that company in the range.
- `qf data update` prints unreviewed suspects for each new month end (`caps.suspects`: the share-count check and the jump check); `qf data check-caps --month YYYY-MM` lists any month. The web's data-quality page writes verdicts through `caps.add` — the same row a human would write.
- **Do not add an auto-exclusion rule**, and do not write verdicts on your own judgement — propose them; Allen decides.

## Daily prices: bad prints are hand-reviewed too

A close that jumps and comes straight back is almost always FMP's mistake (MSGK 2026-10-26: 388.63 → 164.03 → 305.42), but real ones exist (a failed trial, a halt), so the same rule as caps applies — `qf/data/spikes.py`, verdicts in `qf/data/price_reviews.csv` (in git):

- `suspects`: a day whose return is at least `SPIKE` (40%) in size, followed by a day that takes back at least `RECOVER` (half) of it in log terms, in a company of `MIN_MCAP` ($1B) or more at the month end before — below that such jumps are mostly real (2025-10 → 2026-10: 471 suspects, 6 at $1B+). Printed by every `qf data update`; `qf data check-prices --since D [--all]` lists them.
- `wrong` → `Data(universe="qf")` blanks that close and the returns into and out of it (`p6` untouched); `real` → stop flagging it.
- The web's data-quality page lists the same suspects and writes verdicts through `spikes.add` — the same row a human would write.
- The IBKR loop refuses to send an order in a company with an unreviewed suspect in its last 10 sessions (`qf/live/daily.py`, check 价格异常).
- **No auto-exclusion; propose verdicts, Allen decides** — as for caps.

## Fixing upstream data

A bug in how a research stage built its data is fixed **in that stage** (e.g. P6's `prices.py` quarter-end price, design doc 10e), then the stage and `qf data import` are rerun — not patched with a second implementation inside `qf`. Keep the pre-fix panel (`data/p6/monthly_panel_v1.parquet` → `p6_legacy`) so `universe="p6"` still reproduces P5–P12.

## Backups

`data/` is gitignored (~8 GB; `data/qf/` ~560 MB). Two layers, in `backup.py`:

- local snapshots `data/qf_backup/<last session>_<data version>/` (APFS clones, mtimes preserved so the data version is unchanged; the last 10 kept — two weeks of daily updates);
- R2 `r2://quant-lab/qf/<same name>/` — per-file upload with sha256, `backup.json` written last marks a complete copy. Old snapshots are expired by an R2 lifecycle rule, not by code.
- `qf data restore NAME` downloads into `data/qf_restore/NAME/` and verifies; it **never overwrites `data/qf/`**. Keep it that way.

Credentials (`FMP_API_KEY`, `SEC_USER_AGENT`, `R2_*`, `NEON_URL`) live in `.env`, never in code or logs.
