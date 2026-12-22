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

Cloud Scheduler gives up on a request after at most 30 minutes, and a run takes about 40 (most of it is fetching prices and market caps, one FMP call per security; see [Which stocks are fetched each day](#which-stocks-are-fetched-each-day)). Cloud Run only gives an instance CPU while a request is open. So the start is a request that starts another request:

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

## Which stocks are fetched each day

Prices and market caps take one FMP call per security, so they are most of a run. The update fetches in full only the stocks that can be in a stock pool, and watches the rest (`_due` in `quantlab/data/update.py`):

```mermaid
flowchart LR
    T["Top 3,600 by market cap<br/>(any of the last 20 sessions)<br/>+ ETFs + new listings"] --> F["Fetched in full:<br/>the last 5 sessions"]
    S["The smaller ones"] --> Q["batch-quote:<br/>one call per 800"]
    Q -->|"cap reaches the<br/>3,600th's"| C["Fetched from their<br/>last price to today"]
    S -->|"their turn: a tenth<br/>of them each day"| C
    S -->|"gone from the list"| C
```

- The pool is the top 3,000 by market cap; its edge was between $210M and $370M in 2025 and 2026. The 600 extra are the margin, and a stock stays in full for 20 sessions after it drops out of the top 3,600, so one near the line doesn't go in and out every day.
- A watched stock is fetched from its last price whenever it is fetched, in one call per table (FMP's history endpoints take a date range). So its history never keeps a hole: at most the last ten days are missing until its turn.
- A data source without quotes, or data with no more than 3,600 securities, fetches everything in full.
- About 27% fewer calls than fetching everyone (2026-12: 5,176 tracked securities, about 1,560 watched).

## Why calling it again is safe

There is no retry logic in the pipeline. Three properties make it unnecessary:

- **Idempotent steps.** Each step first checks whether its result already exists (the data's last day, the features table's days, the result file) and skips if so. Call it ten times and the work is done once.
- **One run at a time.** The pipeline lock means a second call stops at once with `busy`. On a laptop it is the file `data/.lock`, there while a run holds it and touched by its holder every 60 seconds (a file every process sees the same, a node's container included). With a bucket as the master it is an object in the bucket that its holder rewrites every 60 seconds. Either way a holder silent for 5 minutes is taken to be dead, and the next run takes over.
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

## Data checks: block and warn

```mermaid
flowchart LR
    U["Update staged<br/>(not committed)"] --> C{Each check}
    C -->|block fails| X["Nothing committed<br/>alert, no result files"]
    C -->|warn fails| W["Commits<br/>flagged in jobs/checks/"]
    C -->|all pass| OK[Commits]
```

The update runs every check on what the data **would** look like if committed (`quantlab/data/quality.py`). Each check has a level:

| Level | When it fails | Checks |
|---|---|---|
| block | Nothing is committed, the run stops at the data step, no result files that night | `calendar.matches_exchange`, `prices.has_day` (SPY has a price), `prices.coverage` (at least 90% of the securities fetched have a price for the day), `prices.fetch_failures` (at most 2%), `caps.coverage` (95% of priced stocks have a cap), `keys.unique`, `known.not_null`; and the ones left out item by item before they can stop anything ([Suspect values are left out](#suspect-values-are-left-out)): `splits.consistent` (a split the raw price didn't follow), `caps.suspects`, `prices.suspects`, `dividends.suspects` (unjudged suspect values in the last 10 trading days; a dividend by its ex-date) |
| warn | Commits; the failure is recorded in `data/jobs/checks/<day>.json` | `rows.jump`, `prices.restated`, `statements.fresh`, `fx.coverage`, `fx.jumps`, `ff.fresh`, `adjust.matches_fmp` (our adjusted returns vs FMP's, on 200 sampled stocks) |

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
  [pass] splits.consistent (block): No splits in the last 10 days
  [pass] caps.coverage (block): 2024-12-31: 83 of 83 priced securities have a market cap (100.0%)
  …
  [pass] ff.fresh (warn): Fama-French monthly data ends 2024-12-31, 0 days ago (warns after 75 days)
```

## Suspect values are left out

A suspect value never stops the update and never waits for a person. The rules below ([Suspect values and human review](#suspect-values-and-human-review)) flag a suspect cap, price or dividend, and a split the price didn't follow; whatever they flag is marked unconfirmed and **left out by default** (`quantlab/data/settle.py`). No other source is asked. `ql data review` lists what was left out, the most traded stocks first, for anyone who wants to put back what is right; nobody has to.

```mermaid
flowchart LR
    U[ql data update] --> C{"Suspect<br/>value?"}
    C -->|no| OK[Saved]
    C -->|yes| L["Left out<br/>(unconfirmed)"]
    L --> OK
    L -.->|optional| R["ql data review:<br/>put back what is right"]
```

| Flagged | Left out |
|---|---|
| Suspect market cap (a run of days) | those days' caps: every read falls back to the day before |
| Suspect price (a run of days) | those days' prices: every read sees them blank |
| Suspect dividend (one ex-date) | the dividend: no read returns it, so no backtest pays it and total returns ignore it |
| Split that doesn't add up | the split record: prices are adjusted as if it never happened; the stock stays |

- A split takes only its own record: the price didn't move by the ratio, so the record is most likely what's wrong (WY's 2010 special dividend recorded as a 2-for-1, AKR's "156-for-1"). Setting the whole stock aside instead would have dropped 71 listed stocks from Allen's data, Globe Life among them. If FMP only dated a real split a day early, its jump shows up as a return until a person judges the split real.
- The verdicts go to `reviews.csv` like a person's, as `wrong` with `set_by` `unjudged`. A person's verdict always wins: a value already judged is never flagged again, and a later verdict replaces `unjudged`.
- A split left out makes the update start over, so that nothing is built on it.
- The rules flag well under 0.1% of the values, mostly in small companies, and some of what they flag is in fact right. Leaving it all out costs little; asking anyone about it costs a person's time on every update.

**The whole history once.** The update looks at the last 10 trading days. The rest of the history is swept once: at the end of the first load (before features are built), or by the first `ql data update` after this change on data loaded before it. From then on each update sweeps only from the last day swept (`data/jobs/swept.json`). The dividend check came later (2026-12-18): data swept before it has its dividends' whole history swept once, by the next update. It reads only our own data, in seconds.

When a block check that is not about a suspect value stops the update (coverage, a missing SPY price), nothing is written, but what the stopped try fetched is kept in `data/stage/answers/<day>/` (`quantlab/data/providers/answers.py`): the rerun asks FMP nothing it already asked, so it takes a minute instead of the whole fetch again (15 minutes on the whole market). If the source has fixed its data since, `ql data update --fresh` asks again. The kept answers are deleted when the update commits, when the source didn't have the day yet, or when another day is updated.

From 2026-12-01 to 12-14 a bad split put its stock in "quarantine" and the update went on; from 12-14 to 12-15 anything a person hadn't judged stopped the update, with Yahoo Finance asked first as a second opinion. That made a new user judge about 90 items after the first load, one by one, and Yahoo rate-limited and timed out too often to rely on.

## When the data is blocked

```mermaid
flowchart LR
    B[A block check fails] --> A["Alert email<br/>(once per day)"]
    B --> K["ql admin data blocked"]
    K --> W["wait:<br/>FMP incomplete,<br/>next call retries"]
    K --> C["code:<br/>fix, merge to main,<br/>next call retries"]
```

On a laptop, `ql data update` prints this itself when a check stops it. `ql admin data blocked` (`quantlab/data/blocked.py`) prints whether the data is blocked: which day, which checks, how many attempts, and how to release each one. Every block check has a fix type: **wait** (most likely FMP hasn't caught up: coverage, SPY's price, fetch failures), or **code** (duplicate keys, empty `known_date`: something in our code or FMP is broken). Suspect values are settled before they can block (above).

Once released, the next scheduled call does the current grading day. Grading days missed while blocked are not backfilled by the schedule; `ql admin data blocked` lists them with the exact commands to run, **latest day first**: the latest run fetches the data once, and the earlier days then skip the data step.

## Suspect values and human review

Some values look wrong without being provably wrong. The pipeline only **finds** them and never fixes anything on its own:

| Kind | Rule (only companies above $1 billion) |
|---|---|
| Suspect market cap | More than 3× reported shares × close with turnover under 1%, or a 1.5× jump the price didn't make |
| Suspect price | A one-day move over 50% that comes back within 20% of where it started within 10 trading days |
| Suspect dividend (any size of company) | At or above the raw close of the trading day before its ex-date; with a split that day, at or above the close in new shares too |

Each is left out by default ([Suspect values are left out](#suspect-values-are-left-out)); `ql data review`, below, lists what was left out.

No real dividend can reach the price before it: the stock would be worth nothing afterwards. FMP has WHLR paying $340 a share in 2017 on an $11 stock (the real dividend was about $0.34); held short, it cost a backtest $817,020. In Allen's data (2026-12-18) the rule flags 127 of 140,736 dividends, on 26 stocks, all but 5 of them low priority. Dividends of half the price or more are often real (spin-offs and liquidations: Philip Morris out of MO in 2008, TripAdvisor out of EXPE in 2011), so the line is the price itself, not lower. The engine keeps its own guard too ([The engine](5-engine.md)), for data not swept yet.

A "wrong" verdict also changes what is read. The next daily update copies every "wrong" verdict into the `wrong_values` table, part of the data version, and every `DataPortal` leaves those values out: the price that day is blank, the market cap falls back to the day before, and a dividend is not there at all. Features, strategies, backtests and research on a laptop all see the same thing, and an old backtest on its own data version still reproduces.

> [!NOTE]
> A verdict takes effect at the next daily update, not the moment it is saved. Features already written for past days keep the old value until they are rebuilt.

## Looking at what was left out

This is optional. At the end of an update a line says what was left out and how much of it is high priority, and how many notes there are:

```
✓ Updated to 2026-12-15
  Suspect, so left out: 1 split, 41 runs of values; 3 high priority (optional: look at them)
    uv run ql data review
  3 notes (new securities, ...):
    uv run ql data review
```

`ql data review` (`quantlab/data/review.py`) goes through them one at a time, by priority: the stock's median daily dollar volume (close × volume over its history), the most traded first. That is how much the stock matters to a backtest, and unlike its market cap it isn't moved by the share count that is so often the suspect part. Everything is listed, the **high** priority ones first ($100 million a day or more, `PRIORITY`), then medium ($20 million or more) and low; what stopped an update comes before them and the notes after. On five years of data that is a few dozen high priority items, against a couple of thousand in all, so stop when the rest matters too little: `q` quits at any time, and what you didn't answer stays left out.

| What | Your answer |
|---|---|
| Split left out: it doesn't add up | real: fetched again and written back at the next update; wrong or skip keeps it out |
| Market cap left out (a run of days) | real puts it back from the next update; wrong or skip keeps it out |
| Price left out | the same |
| any of these, on a security that is not a stock at all | not a stock: no longer tracked |
| Note (last in the queue): something an update recorded in `data/jobs/issues.json`, like a new security, an inferred symbol change, a split announced before the price moved | seen (closed) or keep |

Each item shows the closes (and market caps) a few trading days before and after, with its own days marked `>`, so you can judge it without looking anything up:

```
[1/3] Market cap left out  XYZ  2026-11-12  (high priority)
  market cap $292.0B is 1937.9x reported shares × close, daily turnover 0.00%
    2026-11-07         41.2  cap $3.10B
    2026-11-10        40.85  cap $3.07B
  > 2026-11-12        40.95  cap $292.00B
    2026-11-13         40.9  cap $3.08B
  r = the market cap is right: put it back from the next update; w or s = keep it out
  n = it is not a stock at all (a bond, a note): no longer tracked or asked about from the next update
  (real, wrong, not a stock, skip, quit) [r/w/n/s/q] >
```

**Not a stock** is for a security FMP lists as common stock that isn't one: ELC, a mortgage bond of Entergy Louisiana trading around $18, came with a share count that jumped six-fold overnight. Answering `n` records it in `reviews.csv` (kind `stock`, verdict `wrong`); the next update makes it `security_type` `other`, like a preferred or a warrant: registered, no longer fetched, never in a stock pool, and none of its values asked about again. A file with `{"kind": "stock", "symbol": "ELC", "from": "…", "verdict": "real", "source": "…"}` given to `--apply` (below) undoes it. Names alone can't find these (most companies with "Mortgage" or "Senior" in the name are real stocks), so a person decides.

The same queue is on the data node's page, with the same four answers and an Undo ([The data node's page](11-live-trading.md#the-data-nodes-page-what-it-is-doing-and-the-review)).

Your git user name is recorded as the judge. The queue lists what the updates recorded: data pulled before 2026-12-15 and not updated since was never swept for suspect values, and `ql data review` says so until the next update sweeps it once.

The command has three options, and nothing else (2026-12-18):

```bash
uv run ql data review                                # one by one, high priority first; q stops
uv run ql data review --list                         # the first 50 and how many at each priority, asking nothing
uv run ql data review --json                         # all of it as JSON, for an AI agent (below)
uv run ql data review --apply verdicts.json          # record a file of verdicts: an agent's, or one you wrote by hand
```

To record a verdict without going through the queue (you already know the answer), write it in the `--apply` format below and apply it.

### Letting an AI agent judge them

Most of these a person can't settle from the numbers alone; it takes looking things up (a split announcement, the share count in a filing). An AI agent on your laptop, such as Claude Code, can do that. QuantLab only gives it the queue and takes its answers:

In Claude Code the repository's skill does all of it: type `/review-data` (or ask it to review the data queue). It reads the queue, looks each item up, shows you its verdicts with their sources, and records them once you say yes (`.claude/skills/review-data/SKILL.md`). By hand, or with another agent:

```bash
uv run ql data review --json                         # JSON on stdout: every item, the prices around it, what each verdict means
# the agent reads it, looks each item up, and writes verdicts.json in the format under answer.format
uv run ql data review --apply verdicts.json          # record them all at once
```

```json
{"by": "agent:claude",
 "verdicts": [{"kind": "cap", "symbol": "XYZ", "from": "2026-11-12", "to": "2026-11-12", "verdict": "wrong",
               "note": "share count in the 10-Q is 75M, not 7.1B"},
              {"kind": "split", "symbol": "ABC", "from": "2026-12-01", "verdict": "real",
               "source": "https://…/8-K", "note": "1-for-10 reverse split effective 2026-12-01"}],
 "close_notes": [12]}
```

`--apply` checks every entry before it writes anything: an unknown symbol, a bad date or a note that isn't open, and nothing is recorded. **A `real` verdict needs a `source`**: real puts values back into every backtest, while an item with no verdict simply stays left out, which is the safe default. So an agent that can't confirm something should leave it out of the file. The source is kept in the verdict's note in `reviews.csv`, and `by` names the agent, so its verdicts can be told apart from a person's.

In cloud mode (`QUANTLAB_MODE=cloud`) the queue is read from the bucket and the verdicts are written to it; the next daily run in the cloud acts on them. Nothing needs uploading separately.

Every write of a verdict or a note, from a person or a file, holds the pipeline lock: the daily pipeline rewrites `reviews.csv` and `jobs/issues.json` too, so while it runs (weekdays from 17:00 US Eastern in the cloud) a write is refused with "try again when it has finished" rather than racing it.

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
| `quantlab/data/update.py` | The data step: fetch, check, commit |
| `quantlab/data/quality.py` | Every check, suspect values, verdicts |
| `quantlab/data/settle.py` | Leaves every suspect value out by default; sweeps the history once |
| `quantlab/data/review.py` | What was left out, for `ql data review` |
| `quantlab/data/blocked.py` | "Data is blocked": where and how to release |
| `quantlab/live/outputs.py` | Result files: produce, write once, index |
| `quantlab/jobs/watchdog.py` | The 21:30 deadline check |
| `quantlab/jobs/alerts.py` | The two alert kinds and their log line |
| `quantlab/jobs/runs.py` | The run records |
| `quantlab/data/lock.py` | The pipeline lock |
| `tests/jobs/test_daily.py` | The tests of the pipeline's order, skips and states |
