# The daily pipeline

Every weekday evening one job on Cloud Run brings the data up to that day's close, checks it, builds the features, writes one result file per live strategy, and moves each paper account one day forward. It is the only thing that writes QuantLab's data. This page shows how a run starts, what each step does, and what happens when something goes wrong.

## The schedule

```mermaid
flowchart LR
    C["16:00<br/>market close"] --> F["17:00<br/>first call of<br/>/tasks/daily/start"]
    F --> R["17:30 to 22:30<br/>a call every 30 minutes,<br/>finished steps skipped"]
    F --> W["21:30<br/>deadline check<br/>/tasks/watchdog"]
```

All times are US Eastern, weekdays.

Two Cloud Scheduler jobs make the calls. Their crons and time zone live in one place, `quantlab/jobs/schedule.py`, and `scripts/scheduler.sh` creates the jobs from them:

| Job | Cron (America/New_York) | Calls |
|---|---|---|
| `quantlab-daily` | `0,30 17-22 * * 1-5` | `POST /tasks/daily/start` |
| `quantlab-watchdog` | `30 21 * * 1-5` | `POST /tasks/watchdog` |

A run works on a **grading day** `D`: the next trading day after now. On a Monday evening, `D` is Tuesday, and the data is brought up to Monday's close (the "data day", the trading day before `D`). Result files are named by `D`: they are what a strategy holds going into that day.

## How a run starts

Cloud Scheduler gives up on a request after at most 30 minutes, and a run takes about 40 (most of it is fetching prices and market caps, one FMP call per security). Cloud Run only gives an instance CPU while a request is open. So the start is a request that starts another request:

```mermaid
sequenceDiagram
    participant S as Cloud Scheduler
    participant A as Cloud Run /tasks/daily/start
    participant R as Cloud Run /tasks/daily
    S->>A: POST (master token)
    A->>R: POST /tasks/daily (same service)
    Note over A: waits 10 s for an answer
    A-->>S: 202 started
    Note over R: runs up to 60 minutes,<br/>CPU held while in flight
    R-->>A: (nobody is listening any more)
```

If `/tasks/daily` answers within those 10 seconds (nothing to do, busy, an error), `/daily/start` passes that answer back instead of 202 (`quantlab/jobs/start.py`).

## One run, step by step

```mermaid
stateDiagram-v2
    [*] --> Lock
    Lock --> busy: lock taken
    Lock --> Data: got the lock
    Data --> waiting: FMP not complete
    Data --> failed: a blocking check failed,<br/>or an error
    Data --> Suspects: committed or<br/>already up to date
    Suspects --> Features
    Features --> failed: build error
    Features --> Coverage
    Coverage --> Results
    Results --> Paper
    Paper --> done: every file written
    Paper --> failed: a strategy failed
    busy --> [*]
    waiting --> [*]
    failed --> [*]
    done --> [*]
```

| Step | What it does | Skipped when |
|---|---|---|
| Lock | Takes one database lock (`pg_try_advisory_lock`); closes run records left "running" by a run that died | — (if the lock is taken: stop with `busy`) |
| Data | `quantlab/data/update.py`: fetch from FMP, run the checks, commit one new version to the bucket | The data already reaches the data day |
| Suspects | Precomputes suspect prices and market caps for the dashboard's Review page (`data_flags`) | Already computed for this data. A failure here only logs a warning |
| Features | Builds the features table for `D` on the daily grid (and the monthly grid on a month's first trading day) | `D` is already in the features table |
| Coverage | Precomputes feature coverage for the Features page (`feature_coverage`) | A failure only logs a warning |
| Results | For each strategy with `"outputs": {"enabled": true}` in its `config.json`: runs it live for `D` and writes `results/<strategy>/<D>.json` | That strategy's file for `D` already exists |
| Paper | For each strategy with `"paper_trade": {"enabled": true}`: replays its paper account up to `D`'s open and stores the day that just closed ([Paper trading](11-paper-trading.md)); ends the account of a strategy switched off. Only for the day that is due, never in a backfill | The account already has that day |

The run ends in one of four states:

| State | Means | What happens next |
|---|---|---|
| `done` | Every step is done or was already done | Later calls that evening find nothing to do |
| `waiting` | FMP doesn't have the day's closing data yet (or it is less than 30 minutes after the close) | Not a failure, no alert. The next call tries again |
| `failed` | A step failed | Recorded; the next call retries the steps not yet done |
| `busy` | Another run holds the lock | Nothing; the other run carries on |

## Why calling it again is safe

There is no retry logic in the pipeline. Three properties make it unnecessary:

- **Idempotent steps.** Each step first checks whether its result already exists (the data's last day, the features table's days, the result file) and skips if so. Call it ten times and the work is done once.
- **One run at a time.** The database lock means a second call stops at once with `busy`. The connection holding the lock sends `select 1` every 60 seconds, because Neon closes a transaction that is idle for 5 minutes.
- **The schedule is the retry.** Twelve calls an evening, each doing only what is left. One strategy failing doesn't stop the others; the run counts as `failed` and the next call tries that strategy again.

Every attempt leaves a record in the database table `job_runs`, one per product and try:

| Column | Example |
|---|---|
| `product` | `data`, `features`, or a strategy's name such as `long_12m` |
| `as_of` | The data day for `data`, the grading day otherwise |
| `attempt` | 1, 2, 3… for the same product and day |
| `status` | `running`, then `succeeded` or `failed` |
| `error_kind`, `error` | `data_not_ready`, `data_check_failed`, `fmp_error`, `model_error`, `internal`, and the message |
| `code_version`, `data_version` | Which code (the Cloud Run revision) and which data version |

The dashboard's **System › Pipeline** page shows these records on its **Records** tab.

### Every call, including the ones that do nothing

A run record exists only when a step ran. A call that found nothing left to do, a call that found the pipeline busy, and every
watchdog check leave none, so each call to `/tasks/daily/start`, `/tasks/daily` and `/tasks/watchdog` also writes one row in
`task_calls` (`quantlab/core/task_calls.py`): who called (Cloud Scheduler, recognised by its `User-Agent: Google-Cloud-Scheduler`, or
a manual `ql admin job start`), when, the HTTP answer, and what it did (the run's steps, or the watchdog's problems). `/daily/start` hands its
row to the run it starts (`call=`), so one call is one row. A row that can't be written logs a warning; the task goes on.

The **Tonight** tab of System › Pipeline draws one night from these rows: a square per call the schedule expected (the crons in
`quantlab/jobs/schedule.py`, not Cloud Scheduler itself), coloured by what it did, the steps that ran as bars, and the watchdog's check.
An expected call with no row within ten minutes shows as **No call received**: the job was paused, or the call never reached the
service. Nights before the first recorded call show as not recorded.

## Data checks: block, warn, isolate

```mermaid
flowchart LR
    U["Update staged<br/>(not committed)"] --> C{Each check}
    C -->|block fails| X["Nothing committed<br/>alert, no result files"]
    C -->|isolate fails| Q["That stock is quarantined<br/>update commits"]
    C -->|warn fails| W["Commits<br/>flagged on the dashboard"]
    C -->|all pass| OK[Commits]
```

The update runs every check on what the data **would** look like if committed (`quantlab/data/quality.py`). Each check has a level:

| Level | When it fails | Checks |
|---|---|---|
| block | Nothing is committed, the run stops at the data step, no result files that night | `calendar.matches_exchange`, `prices.has_day` (SPY has a price), `prices.coverage` (at most 10% fewer prices than the day before), `prices.fetch_failures` (at most 2%), `caps.coverage` (95% of priced stocks have a cap), `keys.unique`, `known.not_null`, `quarantine.size` |
| warn, isolate | The stocks it names are quarantined; the update commits | `splits.consistent`: a split the raw price didn't follow |
| warn | Commits; shown on the dashboard's checks page | `rows.jump`, `prices.restated`, `statements.fresh`, `fx.coverage`, `fx.jumps`, `caps.suspects`, `prices.suspects`, `ff.fresh`, `adjust.matches_fmp` (our adjusted returns vs FMP's, on 200 sampled stocks) |

Every check's result is written to the database table `data_checks`. You can run the checks yourself on any data directory:

```bash
uv run ql admin data check
```

On the fake data:

```text
  [pass] calendar.matches_exchange (block): 2019-01-02 to 2024-12-31: all 1,510 trading days match
  [pass] prices.has_day (block): SPY has price for 2024-12-31
  [pass] prices.coverage (block): 2024-12-31: 83 securities with prices, 83 on the previous trading day (100.0%)
  …
  [pass] splits.consistent (warn): No splits in the last 10 days
  [pass] caps.coverage (block): 2024-12-31: 83 of 83 priced securities have a market cap (100.0%)
  …
  [pass] ff.fresh (warn): Fama-French monthly data ends 2024-12-31, 0 days ago (warns after 75 days)
```

## Quarantine

One bad stock used to stop the whole update: before 2026-12-01, a split FMP got wrong for one small company meant no strategy wrote results until a person judged it. Now a check that names single stocks **quarantines** them instead, and the update carries on.

```mermaid
flowchart TB
    F["splits.consistent fails<br/>for one stock"] --> L["On the list<br/>(quarantine table)"]
    L --> H["Left out of every<br/>DataPortal read"]
    L --> R["Each later update:<br/>refetch its splits and prices<br/>near the problem day, check again"]
    R -->|"passes now, or a person<br/>judged the split real"| OFF[Off the list]
    R -->|still wrong| L
    F2["More than 20 stocks<br/>at once"] --> B["Looks systematic:<br/>block the update"]
```

- The list is a table in the data (`quarantine`), not in the database. Only the daily update writes it, so it is part of the data version: a backtest on one version always sees the same stocks.
- A quarantined stock is invisible to features, the universe, strategies and backtests, as if it didn't exist. The dashboard's data pages still show it (they open the portal with `quarantined=True`) so a person can look.
- Each update refetches the stock's splits and prices from 30 days before its problem day. If FMP fixed the data, the stock comes off the list by itself.
- A person can judge the split on the dashboard (Data → Review) or on the command line. "Real" releases the stock at the next update; "wrong" keeps it quarantined until the data is fixed.
- More than 20 new stocks in one update (`MAX_NEW` in `quantlab/data/quarantine.py`) looks like FMP or our code is broken, so `quarantine.size` blocks the update instead.
- Going on and off the list is recorded in `data_issues`, so the history stays visible.

```bash
uv run ql admin data suspects --kind split                                  # splits keeping a stock quarantined
uv run ql admin data review --kind split --symbol <symbol> --from <split day> --verdict real --by <name>
```

Writing a verdict needs write access to the database (the owner's account, or an admin on the online dashboard): the member account in `.env` can't.

## When the data is blocked

```mermaid
flowchart LR
    B[A block check fails] --> A["Alert email<br/>(once per day)"]
    B --> K["'Data is blocked' card<br/>ql admin data blocked"]
    K --> W["wait:<br/>FMP incomplete,<br/>next call retries"]
    K --> R["review:<br/>judge items<br/>on the dashboard"]
    K --> C["code:<br/>fix, merge to main,<br/>next call retries"]
```

The dashboard's overview shows a "Data is blocked" card (`ql admin data blocked` prints the same, `quantlab/data/blocked.py`): which day, which checks, how many attempts, and how to release each one. Every block check has a fix type: **wait** (most likely FMP hasn't caught up: coverage, SPY's price, fetch failures), **review** (judge items one by one), or **code** (duplicate keys, empty `known_date`, too many quarantines: something in our code or FMP is broken).

Once released, the next scheduled call does the current grading day. Grading days missed while blocked are not backfilled by the schedule; the card lists them with the exact commands to run, **latest day first**: the latest run fetches the data once, and the earlier days then skip the data step.

## Suspect values and human review

Some values look wrong without being provably wrong. The pipeline only **finds** them and never fixes anything on its own:

| Kind | Rule (only companies above $1 billion) |
|---|---|
| Suspect market cap | More than 3× reported shares × close with turnover under 1%, or a 1.5× jump the price didn't make |
| Suspect price | A one-day move over 50% that comes back within 20% of where it started within 10 trading days |

They are listed on the dashboard's Review page (precomputed by the suspects step into `data_flags`), and an admin marks each one real or wrong (`data_reviews`).

A "wrong" verdict also changes what is read. The next daily update copies every "wrong" verdict into the `wrong_values` table, part of the data version, and every `DataPortal` leaves those values out: the price that day is blank, and the market cap falls back to the day before. Features, strategies, backtests and research on a laptop all see the same thing, and an old backtest on its own data version still reproduces.

> [!NOTE]
> A verdict takes effect at the next daily update, not the moment it is saved. Features already written for past days keep the old value until they are rebuilt.

## Features and result files

After the data commits, the features step builds the features table for `D` from data up to the previous close, and commits it as another data version. Then each live strategy runs once in live mode for `D`, the same algorithm a backtest runs, and its insights are wrapped into a result file:

```text
results/long_12m/2026-12-02.json     one per strategy and day; never rewritten
results/long_12m/index.json          the list of days and the latest one; updated daily
```

A result file is written once. Producing it again is a no-op, which you can see on your own copy of the fake data:

```bash
QUANTLAB_ENV_FILE= QUANTLAB_DATA=/path/to/my-fake uv run ql admin results produce long_12m --date 2024-12-31
```

```text
done: results/long_12m/2024-12-31.json: 75 insights (up 73), version v5
```

The second time:

```text
skipped: results/long_12m/2024-12-31.json already exists
```

What is in a result file and how readers fetch it: [Daily outputs](../tutorials/5-daily-outputs.md).

## The watchdog and alerts

At 21:30 the watchdog (`quantlab/jobs/watchdog.py`) checks two things, and each problem becomes one alert:

- every live strategy has its result file for the grading day; if not, it says why from the run records (the strategy's last error, or the data or features step it is stuck behind);
- every migration in `sql/` has run on the database (they are run by hand, so this is the reminder).

```mermaid
flowchart LR
    P["Pipeline or watchdog"] -->|"one log line<br/>QUANTLAB_ALERT kind: …"| L[Cloud Run logs]
    L --> M["Cloud Monitoring<br/>alert policy"]
    M --> E[Email to the owner]
```

There are only two alert kinds, both meaning "a person is needed" (`quantlab/jobs/alerts.py`):

| Kind | Fired by | When |
|---|---|---|
| `data_check_failed` | The data step | A block check failed. Once per data day, not on every retry |
| `deadline` | The watchdog | A result file is missing at 21:30, or migrations haven't run |

Ordinary failures don't alert: the next call retries them. A second email policy, "quant-lab: scheduled call failed", fires when a scheduler call fails or a `/tasks/` request returns a 5xx.

## Reruns and backfills (owner only)

Starting a run by hand needs the master token, which only the owner has (`~/.config/quantlab/prod.env`):

```bash
QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start daily --as-of <grading day>   # same request Cloud Scheduler sends
QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start watchdog
```

`ql admin job start` asks the online service to run it; nothing runs on the laptop. A past grading day skips the data step (the data is already further along) and builds features and results from the data known at that time.

If bad data was committed, the owner can point the bucket's `CURRENT` back to an older version: `POST /tasks/rollback?version=<version>`, or `ql admin job rollback <version>` with `~/.config/quantlab/prod.env`. It takes the pipeline lock, so it can't happen during a run. Nothing is deleted; only the pointer moves.

> [!NOTE]
> `ql admin job daily` runs the whole pipeline on your machine, but it needs a database for the lock and the run records, so it doesn't work on the fake data alone. The pipeline's tests (`tests/jobs/`) run it against fake steps and a temporary Postgres instead.

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/jobs/schedule.py` | The crons, the grading day, which days need a manual rerun |
| `quantlab/jobs/http.py` | The `/tasks` endpoints |
| `quantlab/jobs/start.py` | Starting a run without waiting for it |
| `quantlab/jobs/daily.py` | The pipeline: order, skips, lock, states, run records |
| `quantlab/jobs/steps.py` | The real step functions plugged into it |
| `quantlab/data/update.py` | The data step: fetch, check, quarantine, commit |
| `quantlab/data/quality.py` | Every check, suspect values, verdicts |
| `quantlab/data/quarantine.py` | The quarantine list and its rules |
| `quantlab/data/blocked.py` | "Data is blocked": where and how to release |
| `quantlab/live/outputs.py` | Result files: produce, write once, index |
| `quantlab/jobs/watchdog.py` | The 21:30 deadline check |
| `quantlab/jobs/alerts.py` | The two alert kinds and their log line |
| `quantlab/core/runs.py` | The `job_runs` records |
| `quantlab/core/task_calls.py` | One row per call to a scheduled task (`task_calls`) |
| `quantlab/api/internal/pipeline.py` | System › Pipeline: one night's expected calls against the recorded ones |
| `tests/jobs/test_daily.py` | The tests of the pipeline's order, skips and states |
