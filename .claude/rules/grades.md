---
paths:
  - "quantlab/sweetvaluelab/**"
  - "quantlab/models/**"
  - "tests/sweetvaluelab/**"
---

# Grades: versions and publishing (`quantlab/sweetvaluelab/`, to be handed to quant-trading)

This whole directory is sweetvaluelab.com's business; it runs as usual until the handover and is deleted afterwards (Allen 2026-11-26). The platform touches it only at the wiring points
(`WIRING` in `tests/test_boundary.py`). The platform's output to the outside is the daily results (`quantlab/outputs.py`);
tiering from the results files matches the grades published here stock by stock (`tests/sweetvaluelab/test_from_results.py`).

## Strategies (products)

- The list lives only in `quantlab/sweetvaluelab/products.py`: `grades` (long-term grades, beating SPY over 12 months), `grades_short` (short-term signal, rank of the return over 7 trading days among all stocks).
  **Adding a strategy changes only the registry**; the pipeline, the deadline check, the tier-change cap and the console all read it. In the database, grades, publish records and run records are split by a `product` column; no new tables needed.
- Tiers: S 10% / A 20% / B 40% / C 20% / D 10% (schema 2), universe `us_top3000_adv1m`.
- `quantlab/sweetvaluelab/contracts/grades.py` is the output format agreed with the website, copied verbatim from the old project: **never change a byte**.

## Versions (code in `quantlab/models/`, one module per version)

- A module must have `VERSION` (globally unique), `PRODUCT`, `SCHEMA`, `UNIVERSE`, `FEATURES`, `DESCRIPTION` and `score(x) -> (score, reason)`.
  `score` is a pure function: it reads no data and doesn't look at the clock. x is the factor table for one grade date (row index sid, universe only).
- **Trained models** (`short_v1`): the trees are in `<data dir>/models/<version>/model.json.gz`, never changed once written, with `MODEL_SHA256` hard-coded in the module;
  scoring walks the trees with numpy (`_trained.py`); production doesn't install LightGBM. Retraining = a new version number plus a new module: `ql study short-train short_v2`,
  the model file is uploaded to the bucket's `models/` automatically, then publish with `ql versions release short_v2 --from …` (which first backfills a year of history). For a model trained on the full history, scores on days the training saw don't count.

## Versions and publishing (Allen 2026-11-25: like git, each strategy has a chain of versions, and each day has exactly one current version)

- **The concepts "model, primary model, shadow, retired" are gone**: version = strategy + version number; current version = the one in use that day; all others are past versions.
- **Publishing = switching the current version**: `ql versions release v6 --from <grade date>`. If not registered yet, it is registered from the model file automatically;
  first it backfills this version's history for the year before `--from` (`--history-from` changes the start, `--no-history` skips it); if the backfilled history has failures or conflicts, it doesn't switch;
  then from `--from` on it becomes current, and the previous current version ends the day before. Switching back to a past version is also one publish. `ql versions list` shows all versions and publish records.
  **The console can't publish** (Allen 2026-11-25): in the console a version is only a label (at the top of the strategy page, "Long-term grades · 12 months · v5"); switching versions uses only this command.
  **Until the handover is done, the platform's daily results must switch too**: `ql results history` to backfill history, and change `version` in `strategies/<ID>/config.json`
  (steps in `.claude/rules/point-in-time.md`); the versions on both sides must match.
- Publish records are stored in `grades_role_assignments` (the ones with `role = primary`); a database constraint: each strategy has only one current version per day.
  `role = shadow` rows are shadows from before 2026-11-25, history only (sql/036 ended the ones still open); the code no longer writes them.
- The daily pipeline runs only the current version of each strategy. `ql grades run --models X --test` can try any registered version (the version gets `-test` and is not in the website's pull list).
- **Published grades never change** (CLAUDE.md rule 5): each "date + version" is published only once. A rerun with the same content is recorded as duplicate, different content as conflict; neither changes what was published. To correct, use a new version number.
- Checks before publishing (`daily.validate`): universe size, count per tier, and the share of tier changes versus the previous grade date (cap in the registry: long-term 40%, short-term 60%).

## Version scores (`quantlab/sweetvaluelab/scores.py`, table `version_scores`)

- Once the answers are known, published grades are checked against real price moves: one row per version, grade date and horizon (Rank IC, mean return per tier, and share beating SPY).
  Horizons are in the registry's `score_horizons` (trading days; the first is the official one: long-term 252, short-term 7; long-term also has 21 and 63 as early reference), and the main metric is `main_metric`.
- The last step of the daily pipeline after publishing (`scores`) computes the ones whose answers just came due; if it can't, it only logs, without affecting grades. To fill everything at once: `ql versions score`.
- `live` = published on or before the grade date (the real exam); false = history backfilled afterwards. `in_sample` = days the training saw (the model module's `TRAINED_THROUGH`), which don't count.
  A newly trained version must set `TRAINED_THROUGH` in its module, or the days on which it saw the answers get mixed into its scores.
- The console's "Scores" tab (`/s/<strategy>/scores`) shows the current version by default, with past versions selectable at the top right; the definitions (t-stats, how periods are split) live only in `live.summary`; the API and frontend don't compute their own.

## How the website reads (sweetvaluelab; neither the API nor the contract has changed)

- It pulls `/v1/feed` (long-term) and `/v1/short/feed` (short-term, since 2026-11-25) by publish sequence number; each strategy hangs under the registry's `v1_prefix`.
  It pulls `role=primary,shadow`, so everything published reaches the website and can't be taken back.
- `role` in the API: `primary` = that day's current version; `shadow` = backfilled history (`job.HISTORY_ROLE`), which the website stores but doesn't show.
  The website takes the version of "the latest day's role=primary row" as the current version, so as soon as a new version's first primary row arrives, the website switches over.
- The website's stock page plots a year of daily grades from the **current version**, so backfill history before switching versions, or the chart restarts from the switch day.
- Backfilling past days: `ql grades backfill --from --to [--product]` publishes with each day's current version, in date order from earliest to latest.
  It is "history recomputed on today's data version": each day sees only data knowable at the time, and the publish time is now.

## Changing interfaces

There is no separate interface spec any more (2026-11-22): **the code and tests are the spec**. When changing an existing function signature, table columns, an endpoint's response, or anything agreed with the website,
write down under "Risk" in the PR description what changed and who is affected.
