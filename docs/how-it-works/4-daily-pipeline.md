# The daily pipeline

The daily pipeline brings the data up to the latest close with your FMP key, checks it, builds the features, and writes one result file per live strategy. It is the only thing that writes the tables. You run it with `ql admin job daily`; on the optional cloud deployment Cloud Scheduler runs it every weekday evening ([Deploying to Google Cloud](9-cloud-deployment.md)). This page shows how a run starts, what each step does, and what happens when something goes wrong.

## The schedule (cloud deployment)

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

If `/tasks/daily` answers within those 10 seconds (nothing to do, busy, an error), `/daily/start` passes that answer back instead of 202 (`quantlab/cloud/start.py`).

## One run, step by step

```mermaid
stateDiagram-v2
    [*] --> Lock
    Lock --> busy: lock taken
    Lock --> Data: got the lock
    Data --> waiting: FMP not complete
    Data --> failed: a blocking check failed,<br/>or an error
    Data --> Features: committed or<br/>already up to date
    Features --> failed: build error
    Features --> Results
    Results --> done: every file written
    Results --> failed: a strategy failed
    busy --> [*]
    waiting --> [*]
    failed --> [*]
    done --> [*]
```

| Step | What it does | Skipped when |
|---|---|---|
| Lock | Takes the pipeline lock (`quantlab/data/lock.py`); closes run records left "running" by a run that died | — (if the lock is taken: stop with `busy`) |
| Data | `quantlab/data/update.py`: fetch from FMP, run the checks, commit one new data version | The data already reaches the data day |
| Features | Builds the features table for `D` on the daily grid (and the monthly grid on a month's first trading day) | `D` is already in the features table |
| Results | For each strategy with `"outputs": {"enabled": true}` in its `config.json`: runs it live for `D` and writes `results/<strategy>/<D>.json` | That strategy's file for `D` already exists |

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
- **One run at a time.** The pipeline lock means a second call stops at once with `busy`. On a laptop it is a file lock on `data/.lock`, released by the system if the process dies. With a bucket as the master it is an object in the bucket that its holder rewrites every 60 seconds; a holder silent for 5 minutes is taken to be dead, and the next run takes over.
- **The schedule is the retry.** On the cloud deployment, twelve calls an evening, each doing only what is left. One strategy failing doesn't stop the others; the run counts as `failed` and the next call tries that strategy again.

Every attempt leaves a run record, one per product and try, in `data/jobs/runs/<day>.json` (`quantlab/jobs/runs.py`):

| Field | Example |
|---|---|
| `product` | `data`, `features`, or a strategy's name such as `long_12m` |
| `as_of` | The data day for `data`, the grading day otherwise |
| `attempt` | 1, 2, 3… for the same product and day |
| `status` | `running`, then `succeeded` or `failed` |
| `error_kind`, `error` | `data_not_ready`, `data_check_failed`, `fmp_error`, `model_error`, `internal`, and the message |
| `code_version`, `data_version` | Which code (the git commit, or the Cloud Run revision) and which data version |

## Data checks: block, warn, isolate

```mermaid
flowchart LR
    U["Update staged<br/>(not committed)"] --> C{Each check}
    C -->|block fails| X["Nothing committed<br/>alert, no result files"]
    C -->|isolate fails| Q["That stock is quarantined<br/>update commits"]
    C -->|warn fails| W["Commits<br/>flagged in jobs/checks/"]
    C -->|all pass| OK[Commits]
```

The update runs every check on what the data **would** look like if committed (`quantlab/data/quality.py`). Each check has a level:

| Level | When it fails | Checks |
|---|---|---|
| block | Nothing is committed, the run stops at the data step, no result files that night | `calendar.matches_exchange`, `prices.has_day` (SPY has a price), `prices.coverage` (at most 10% fewer prices than the day before), `prices.fetch_failures` (at most 2%), `caps.coverage` (95% of priced stocks have a cap), `keys.unique`, `known.not_null`, `quarantine.size` |
| warn, isolate | The stocks it names are quarantined; the update commits | `splits.consistent`: a split the raw price didn't follow |
| warn | Commits; the failure is recorded in `data/jobs/checks/<day>.json` | `rows.jump`, `prices.restated`, `statements.fresh`, `fx.coverage`, `fx.jumps`, `caps.suspects`, `prices.suspects`, `ff.fresh`, `adjust.matches_fmp` (our adjusted returns vs FMP's, on 200 sampled stocks) |

Every check's result is written to `data/jobs/checks/<day>.json` (and the last run's to `data/jobs/checks/last.json`). You can run the checks yourself on any data directory:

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

- The list is a table in the data (`quarantine`), not a note beside it. Only the daily update writes it, so it is part of the data version: a backtest on one version always sees the same stocks.
- A quarantined stock is invisible to features, the universe, strategies and backtests, as if it didn't exist. Code that needs to look at it opens the portal with `quarantined=True`.
- Each update refetches the stock's splits and prices from 30 days before its problem day. If FMP fixed the data, the stock comes off the list by itself.
- A person can judge the split on the command line. "Real" releases the stock at the next update; "wrong" keeps it quarantined until the data is fixed.
- More than 20 new stocks in one update (`MAX_NEW` in `quantlab/data/quarantine.py`) looks like FMP or our code is broken, so `quarantine.size` blocks the update instead.
- Going on and off the list is recorded in `data/jobs/issues.json`, so the history stays visible.

Verdicts are rows in `data/reviews.csv`, beside the data. How to give one: [Judging what an update found](#judging-what-an-update-found).

## When the data is blocked

```mermaid
flowchart LR
    B[A block check fails] --> A["Alert email<br/>(once per day)"]
    B --> K["ql admin data blocked"]
    K --> W["wait:<br/>FMP incomplete,<br/>next call retries"]
    K --> R["review:<br/>judge items<br/>ql data review"]
    K --> C["code:<br/>fix, merge to main,<br/>next call retries"]
```

On a laptop, `ql data update` prints this itself when a check stops it. `ql admin data blocked` (`quantlab/data/blocked.py`) prints whether the data is blocked: which day, which checks, how many attempts, and how to release each one. Every block check has a fix type: **wait** (most likely FMP hasn't caught up: coverage, SPY's price, fetch failures), **review** (judge items one by one), or **code** (duplicate keys, empty `known_date`, too many quarantines: something in our code or FMP is broken).

Once released, the next scheduled call does the current grading day. Grading days missed while blocked are not backfilled by the schedule; `ql admin data blocked` lists them with the exact commands to run, **latest day first**: the latest run fetches the data once, and the earlier days then skip the data step.

## Suspect values and human review

Some values look wrong without being provably wrong. The pipeline only **finds** them and never fixes anything on its own:

| Kind | Rule (only companies above $1 billion) |
|---|---|
| Suspect market cap | More than 3× reported shares × close with turnover under 1%, or a 1.5× jump the price didn't make |
| Suspect price | A one-day move over 50% that comes back within 20% of where it started within 10 trading days |

The ones nobody has judged yet wait for you in `ql data review`, below.

A "wrong" verdict also changes what is read. The next daily update copies every "wrong" verdict into the `wrong_values` table, part of the data version, and every `DataPortal` leaves those values out: the price that day is blank, and the market cap falls back to the day before. Features, strategies, backtests and research on a laptop all see the same thing, and an old backtest on its own data version still reproduces.

> [!NOTE]
> A verdict takes effect at the next daily update, not the moment it is saved. Features already written for past days keep the old value until they are rebuilt.

## Judging what an update found

Everything an update leaves for a person is in one queue. At the end of `ql data update` one line says how much is waiting:

```
✓ Updated to 2026-12-14
  Needs a look: 1 split that doesn't add up, 2 suspect values, 3 notes
    uv run ql data review
```

`ql data review` (`quantlab/data/review.py`) goes through it one item at a time, in this order:

| Kind | What it is | Your answer |
|---|---|---|
| split | A quarantined stock whose split didn't move the price by the ratio | real (the stock comes back at the next update) or wrong (it stays out until the source fixes it) |
| cap | A run of suspect market caps | real, or wrong (every read leaves them out from the next update) |
| price | A run of suspect prices | the same |
| note | Something an update recorded in `data/jobs/issues.json`: a new security, an inferred symbol change, a split announced before the price moved... | seen (closed) or keep |

Each item shows the closes (and market caps) a few trading days before and after, with its own days marked `>`, so you can judge it without looking anything up:

```
[1/3] Suspect price  XYZ  2026-12-11
  close 4.08, day before 40.85 (-90%), next day 40.90 (back to +0% of the day before)
    2026-12-08         41.2  cap $3.10B
    2026-12-09        40.85  cap $3.07B
  > 2026-12-11         4.08  cap $3.08B
    2026-12-12         40.9  cap $3.08B
  r = the price is right; w = it is wrong: every read leaves it out from the next update
  (real, wrong, skip, quit) [r/w/s/q] >
```

Skipped items stay in the queue. Your git user name is recorded as the judge (`--by` to give another). Suspect caps and prices are looked for in the last three months of the data (`--since` for further back).

```bash
uv run ql data review --list                         # only list what is waiting
uv run ql data review --kind price --symbol XYZ --from 2026-12-11 --verdict wrong --note "bad print"
uv run ql data review --close 12                     # mark note 12 as seen
```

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

On the cloud deployment, at 21:30 the watchdog (`quantlab/jobs/watchdog.py`) checks that every live strategy has its result file for the grading day; if not, it says why from the run records (the strategy's last error, or the data or features step it is stuck behind). Each problem becomes one alert.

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
| `deadline` | The watchdog | A result file is missing at 21:30 |

Ordinary failures don't alert: the next call retries them. A second email policy, "quant-lab: scheduled call failed", fires when a scheduler call fails or a `/tasks/` request returns a 5xx.

## Reruns and backfills

On your laptop, run the pipeline for any grading day:

```bash
uv run ql admin job daily                    # the next grading day
uv run ql admin job daily --as-of 2024-11-04 # a past grading day: features and results from the data known then
```

On the cloud deployment, starting a run by hand needs the service's master token (`~/.config/quantlab/prod.env` for the owner):

```bash
QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start daily --as-of <grading day>   # same request Cloud Scheduler sends
QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start watchdog
```

`ql admin job start` asks the cloud service to run it; nothing runs on the laptop. A past grading day skips the data step (the data is already further along) and builds features and results from the data known at that time.

If bad data was committed, point `CURRENT` back to an older version: `ql admin job rollback <version>` (on the cloud deployment, `POST /tasks/rollback?version=<version>`). It takes the pipeline lock, so it can't happen during a run. Nothing is deleted; only the pointer moves.

> [!NOTE]
> On the fake data, `QUANTLAB_ENV_FILE= QUANTLAB_DATA=<fake dir> uv run ql admin job daily --as-of 2024-11-04` runs the whole pipeline: the data step is skipped (the data is already further along), and `short_7d` fails because the fake data has no trained model for it. The pipeline's tests (`tests/jobs/`) run it against fake steps.

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/jobs/schedule.py` | The crons, the grading day, which days need a manual rerun |
| `quantlab/cloud/tasks.py` | The `/tasks` endpoints (optional cloud part) |
| `quantlab/cloud/start.py` | Starting a run without waiting for it |
| `quantlab/jobs/daily.py` | The pipeline: order, skips, lock, states, run records |
| `quantlab/jobs/steps.py` | The real step functions plugged into it |
| `quantlab/data/update.py` | The data step: fetch, check, quarantine, commit |
| `quantlab/data/quality.py` | Every check, suspect values, verdicts |
| `quantlab/data/quarantine.py` | The quarantine list and its rules |
| `quantlab/data/blocked.py` | "Data is blocked": where and how to release |
| `quantlab/live/outputs.py` | Result files: produce, write once, index |
| `quantlab/jobs/watchdog.py` | The 21:30 deadline check |
| `quantlab/jobs/alerts.py` | The two alert kinds and their log line |
| `quantlab/jobs/runs.py` | The run records |
| `quantlab/data/lock.py` | The pipeline lock |
| `tests/jobs/test_daily.py` | The tests of the pipeline's order, skips and states |
