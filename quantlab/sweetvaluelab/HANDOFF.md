# Handover: sweetvaluelab grades move to quant-trading

Decided by Allen, 2026-11-26. Discussion is in the quant-trading issue https://github.com/allenyan513/quant-trading/issues/1130 ;
this file matches that issue (plus one extra section, "What quant-lab deletes after the handover");
once the handover is done, this file is deleted together with all of `quantlab/sweetvaluelab/`.

## In one sentence

From now on quant-lab is a general quant platform that **does no business**: each live strategy writes one results file per day, and whoever needs it reads it.
Splitting into five grades S/A/B/C/D, publishing, "published never changes", the API for the website: that is the website's business and belongs to quant-trading.
All the related code in quant-lab is in `quantlab/sweetvaluelab/`; it keeps running until the handover, and the website doesn't need to change anything yet.

## What quant-lab provides

Every trading day, one result per live strategy, at the production service's read-only data endpoint:

```text
GET https://api-quant-lab-703253475033.us-east1.run.app/files/results/<strategy ID>/index.json
GET https://api-quant-lab-703253475033.us-east1.run.app/files/results/<strategy ID>/<date>.json
Authorization: Bearer <QCLAB_READ_TOKEN>      # read-only token: can only read /files, safer than the master token used today
```

| Website grade | quant-lab strategy ID | Current version |
|---|---|---|
| Long-term grade (`product = 'long'`, reads `/v1` today) | `long_12m` | `v5` |
| Short-term grade (`product = 'short'`, reads `/v1/short` today) | `short_7d` | `short_v1` |

- **When it is there**: the daily pipeline (US Eastern weekdays, every 30 minutes from 17:00) writes it after the feature table and before grades are published.
  So whenever a day's grades can be read on `/v1`, that day's results file is already there.
- **Never changed once written**: one file per day, never changed after it is written. `index.json` is updated daily: `{"strategy", "latest", "version", "days": [...]}`.
  Look at `latest` to see whether there is a new day.
- **Format (format 1)**, code in `quantlab/outputs.py`:

```json
{"format": 1, "strategy": "long_12m", "version": "v5", "as_of": "2026-11-27", "data_through": "2026-11-26",
 "horizon": "12 个月", "generated_at": "2026-11-26T22:41:07Z", "code_version": "...", "data_version": "...",
 "params": {"version": "v5"},
 "insights": [
   {"symbol": "AAPL", "sid": 123, "direction": "up", "period_days": 365, "magnitude": 0.83,
    "confidence": null, "weight": null, "tag": null, "source_model": "v5"},
   {"symbol": "XYZ", "sid": 456, "direction": "flat", "period_days": 365, "magnitude": null,
    "confidence": null, "weight": null, "tag": "missing_data", "source_model": "v5"}
 ]}
```

  - One entry per stock in the universe (`us_top3000_adv1m`). `up` means it got a score, and `magnitude` is the score: bigger is more favoured; only the order matters, it has no other meaning;
    `flat` means no score, and `tag` is the reason (`not_found`, `missing_data`, occasionally `no_score`).
  - `symbol` is that day's ticker, written the same way as `ticker` in `/v1` today (like `BRK.B`; the website's own `toSiteTicker` still applies).
  - Scores and ranks are part of the method: as today, the website only shows grades publicly.

## What the website has to do

Only change "where it reads from". After reading, convert to exactly the same schema 2 content as today and hand it to the existing `ingestGrades`: storage, dedup, pages and KV don't change.

1. **New reader** (replaces `feed` and `grades` in `services/api/src/data/grades/qclab.ts`):
   read `index.json`, then each results file for every day after the last one read. The cursor changes from `seq` to a date; `GRADE_FEEDS` becomes the mapping in the table above.
2. **Result -> schema 2**: port `assign` and `payload` from quant-lab's `contracts/grades.py` to TypeScript, about 40 lines:

```ts
const CUT_TENTHS = [1, 3, 7, 9];                          // S 10 / A 20 / B 40 / C 20 / D 10
const GRADES = ["S", "A", "B", "C", "D"] as const;
const gradeIndex = (i: number, n: number) => CUT_TENTHS.filter((c) => 10 * i >= c * n).length;  // all integers, no floating-point edge cases

function toPayload(r: ResultFile) {
  const up = r.insights.filter((x) => x.direction === "up" && x.magnitude !== null);
  // score high to low; ties alphabetically by ticker (as in quant-lab, so equal scores always get the same rank)
  up.sort((a, b) => b.magnitude! - a.magnitude! || (a.symbol < b.symbol ? -1 : a.symbol > b.symbol ? 1 : 0));
  const n = up.length;
  const graded = new Map(up.map((x, i) => [x.symbol, {
    rank: i + 1, grade: GRADES[gradeIndex(i, n)],
    percentile: n === 1 ? 100 : roundHalfEven1((100 * (n - 1 - i)) / (n - 1)),   // see the note below
  }]));
  const rows = r.insights.map((x) => x.symbol).sort().map((t) => graded.has(t)
    ? { ticker: t, ...graded.get(t)! }
    : { ticker: t, grade: null, rank: null, percentile: null, reason: reasonOf(t) });  // not_found / missing_data; anything else counts as missing_data
  return {
    schema_version: 2, as_of: r.as_of, data_through: r.data_through, generated_at: r.generated_at,
    model_version: r.version, role: "primary",
    universe: { name: "us_top3000_adv1m", size: rows.length }, grade_cuts: [0.1, 0.3, 0.7, 0.9],
    counts: { ...countByGrade(rows), ungraded: rows.length - n }, grades: rows,
  };
}
```

   - **Rounding of percentile**: quant-lab uses Python's `round(x, 1)`, which rounds the exact binary value and takes the even side on an exact half.
     JS `toFixed(1)` takes the larger side on an exact half. They differ only when `n - 1` happens to put a value on `.x5` (e.g. `n - 1 = 2000`);
     the reconciliation in step 4 below will catch it.
   - quant-lab has a matching test: grading from the results files matches what `/v1` publishes today, stock by stock (rank, grade, reason).
     See `tests/sweetvaluelab/test_from_results.py`.
3. **Health check** (`data/health/probes/grades.ts`): replace today's `GET /v1/status` with a look at `latest` in `index.json`.
   quant-lab's own pipeline failures are reported in GitHub Actions. The website only needs to know "is that day's results file there".
4. **Reconcile in parallel, then switch**: at first the new reader only computes and doesn't store; each day compare the converted content with the same day on `/v1` (`payloadHash`,
   excluding `generated_at`). Once both sides match for 5 trading days in a row, switch over.
5. **Token**: after the switch the website only needs the read-only token `QCLAB_READ_TOKEN` (ask Allen), no longer the master token `QCLAB_API_TOKEN`.
6. `services/api/scripts/gen-qclab-universe.ts` gets the universe list from `/v1` today; it can read `symbol` from the results files instead.

### What doesn't need porting

In quant-lab's `quantlab/sweetvaluelab/`, the following exist only because "quant-lab publishes outward". Once the website reads the results files directly they aren't needed:

| In quant-lab | What it does | On the website side |
|---|---|---|
| `v1.py`, `publish.py`, `store.py`, the `grades_*` tables, the publish columns of `job_runs` | publishing, sequence numbers, the `/v1` API | not needed: the website reads files and stores them itself |
| `job.py`, `grade_day` in `daily.py` | computing the grades every day | replaced by `toPayload` above |
| `validate` in `daily.py` | pre-publish checks: universe 1,500-3,500, at least 60% graded, grade changes at most 40% (short 60%) | port into `ingestGrades`' checks if wanted (recommended) |
| `admin.py`, `cli.py` (`ql versions release`, `ql grades backfill`) | switching the current version, backfilling history | the version follows `version` in the results files; history is under `history/` (see below) |
| `scores.py`, the `version_scores` table | version scores: Rank IC and returns per grade once the answer is known | if the website's "grade track record review" (#1078) wants it, compute it there; the quant-lab platform will have generic scores |
| `watchdog.py` | alert when the current version hasn't published in time | replaced by the website's own health check (step 3) |
| `console/`, the grades and scores pages of the console | viewing grades in the quant-lab console | not needed: the website has its own admin |

**Already published history needn't move**: the website has been pulling `/v1` all along, and every entry is already in the website's own database (`data_stock_grade_*`).

## History when switching versions (decided 2026-11-26)

Until now, when quant-lab switched the current version (say v5 -> v6), it first published the new version's grades for the past year (`role = shadow`), so the chart on the website's stock page stayed continuous.
The same now happens in the results files:

```text
GET /files/results/<strategy ID>/history/<version>/index.json     {"strategy", "version", "days": [...], "first", "last"}
GET /files/results/<strategy ID>/history/<version>/<date>.json    same format as the daily results, plus "history": true
```

- quant-lab's order when switching versions: backfill history first (`ql results history <ID> --version v6 --from ... --to <day before the switch>`),
  then change the strategy's version. So when the website reads the first result whose `version` is v6, v6's history is already there.
- **What the website does**: when a day's result has a different `version` from the day before, read that version's `history/<version>/index.json`,
  convert each day in it to schema 2 (the same `toPayload`) and hand it to `ingestGrades` with `role: "shadow"`. Same as receiving backfilled shadows from `/v1` today:
  store them, don't show them. If the history isn't there yet (404), read again next time.
- For the same version and day, the history and the daily results say the same thing (quant-lab has a test: `tests/engine/test_daily_results.py`).
- Never changed once written; if the switch happens a few days later than planned, quant-lab extends the history to the day before the switch (`last` in `index.json` changes).

## Still open

- **Whether the website keeps the names `product = long/short`**: purely the website's own business; quant-lab doesn't care, and the mapping is in the table above.

## Order

| Step | Who | What changes in production |
|---|---|---|
| 1. quant-lab writes results files daily | quant-lab (merged into `dev`, waiting for Allen to release to `main`) | `results/` appears in the bucket |
| 2. New reader + 5 trading days of reconciliation | quant-trading | nothing: `/v1` still in use |
| 3. Switch to the results files and the read-only token | quant-trading | the website stops calling `/v1` |
| 4. Say "switched" in quant-trading#1130 | quant-trading | — |
| 5. Delete `quantlab/sweetvaluelab/`, `/v1`, the grade tables and the wiring points | quant-lab | `/v1` goes offline |

Until step 4 quant-lab doesn't touch `/v1`, and the website can switch back at any time.

## What quant-lab deletes after the handover (step 5, kept for reference)

- All of `quantlab/sweetvaluelab/` and `tests/sweetvaluelab/`.
- The 14 wiring points listed in `WIRING` in `tests/test_boundary.py`; each has a note on what it connects. After deleting, `WIRING` is empty.
- Console: the grades card on the overview, the grades and scores pages under `/s/<strategy>/` (`web/src/pages/Grades*.tsx`, `Scores.tsx`, `StrategyLayout`).
- Tables: `grades_models`, `grades_role_assignments`, `grades_rows`, `version_scores`, the grade rows in `job_runs` (a new migration file).
- The `product=grades,grades_short` parameter in `.github/workflows/daily.yml`, and `/tasks/watchdog`.
- The `PRODUCT` and `SCHEMA` fields in the model modules; `RESERVED` in `quantlab/engine/registry.py`.
- The parts about `/v1` in `CLAUDE.md`, `.claude/rules/grades.md` and `deploy.md`.
