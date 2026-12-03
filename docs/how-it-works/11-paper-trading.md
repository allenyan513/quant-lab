# Paper trading

> [!NOTE]
> The cloud's nightly paper trading is off for now (2026-12-03): `CLOUD = False` in `quantlab/live/paper.py`. Paper trading runs on your laptop, in `ql paper` nodes; the daily pipeline skips its paper step, and `ql admin paper` is not there. Setting it to `True` brings back what this page describes. The account rules below (segments, one file per day, the replay) are the same for a laptop node.

## On your laptop: ql paper nodes

```mermaid
flowchart LR
    S["ql paper start rsi_dip"] -->|first tick now| A["account a1 opens<br/>first orders placed"]
    S --> N["node: a background<br/>Python process"]
    N -->|every 10 min| T["tick, in a child process:<br/>newest data? trade every<br/>day not stored yet"]
    T --> F["data/paper/rsi_dip/<br/>a1/&lt;day&gt;.json, report.html"]
    T --> N
```

| Command | What it does |
|---|---|
| `ql paper start <name> [--every 10m]` | One tick now (so a strategy that fails says so at once, and no node starts), then the node in the background. A second `start` while it runs does nothing |
| `ql paper list` | Every node: `running` (heartbeat fresh), `crashed` (killed or the laptop restarted), `stopped`; and its account |
| `ql paper logs <name> [-n 30]` | The node's log: one line per tick, and any error |
| `ql paper stop <name>` | Stop it after the tick in progress; the account stays |

A tick runs in a child process, so the memory a replay takes is returned when it ends, and `main.py` is read fresh each
time. A tick takes a lock: one per strategy at a time. The node's files sit next to the account in `data/paper/<name>/`:
`node.json` (its process, heartbeat, last tick), `node.log`, `lock` while a tick runs, `report.html`. The code:
`quantlab/live/node.py`.

A strategy with paper trading on runs forward every trading night on simulated money. It keeps one account: cash, positions and the orders waiting for the next open. Nothing real is bought or sold. This page shows how a night works, what happens when the code changes, and where every day is kept.

## One account per strategy

```mermaid
flowchart LR
    C["config.json<br/>paper_trade.enabled: true"] -->|merged to main| N1["first night:<br/>account a1 opens<br/>with set_cash"]
    N1 --> N2["every trading night:<br/>one more day stored"]
    N2 -->|code on main changes| S["a new segment:<br/>same account,<br/>same cash and positions"]
    S --> N2
    N2 -->|enabled set to false| E["a1 ends<br/>(kept, read only)"]
    E -->|enabled true again| N3["a2 opens<br/>with fresh cash"]
```

There is exactly one running account per strategy, the way a QuantConnect paper node is one per project. Turn it on with

```bash
uv run ql admin paper enable <name>
```

which sets this in the strategy's `config.json` (you can also write it by hand), then commit it:

```json title="strategies/<name>/config.json"
"paper_trade": {"enabled": true}
```

That is the only field. Starting cash comes from `set_cash` in the code (the engine's default is $100,000); the account starts on the first night after the change reaches `main`. Like everything that writes production data, it runs only from code on `main`, in the daily pipeline.

| You do | What happens |
|---|---|
| `ql admin paper enable <name>` (sets `enabled` to `true`) and Allen merges it | The next night opens account `a1` and stores its first orders |
| Change the strategy's code or its `parameters` on `main` | The account goes on; a new **segment** starts the next night |
| Set `enabled` to `false` | The running account ends. It stays readable on the Paper trade tab |
| Set it back to `true` | A new account (`a2`, `a3`…) opens with fresh cash |

## A night: replay the segment

```mermaid
sequenceDiagram
    participant P as Daily pipeline (step 5)
    participant B as Bucket paper/
    participant E as Engine (paper mode)
    P->>B: read the account and its stored days
    P->>E: replay the segment, from its first day to D
    Note over E: same fill rules as a backtest,<br/>on D only the events before the open
    E-->>P: every day's cash, positions, fills, orders
    P->>P: compare stored days with the replay (drift)
    P->>B: write the new day(s), once each
```

Every night the pipeline works on the grading day `D` (the next trading day) and `T`, the day that just closed. After the result files it runs **step 5**: for each strategy with paper on, the engine **replays the current segment** from its first day up to `D`, in paper mode (`quantlab/engine/paper.py`):

- **The same fills as a backtest.** An order placed before an open fills at that open, with the same slippage and fees (`quantlab/engine/brokerage.py`, unchanged). See [The engine](5-engine.md#how-an-order-fills).
- **D stops at its open.** On `D`, which the data doesn't reach yet, only the events before 09:30 run. What they order is what fills at `D`'s open: those are the "Next open" orders on the tab.
- **The algorithm sees `live_mode` true**, as in daily production. Training a model inside the strategy is allowed (unlike single-day live mode): the replay retrains as a backtest would, so such a strategy's nights take longer.

Why replay instead of restarting from yesterday's account? Many strategies keep things in memory between days (a rebalance counter, the last selection, a trained model). A replay rebuilds all of it the same way every night; a restart would lose it. A segment is at most as long as the time since the code last changed, so a replay stays short.

Each day not stored yet is then written **once** and never changed. If one or more nights were missed, the same replay fills them in (marked "backfilled").

> [!NOTE]
> A day that is already stored is never rewritten. If tonight's replay gives a different equity for a stored day (a corrected price, a changed engine), the new day is marked with **drift**, and the account continues from the replay. The Paper trade tab shows a Drift strip.

## A code change: a new segment

```mermaid
timeline
    title Account a1
    Segment 1 (code A) : 2026-11-02 opens with set_cash : … one day stored per night
    Segment 2 (code B) : the night after B reaches main : starts from the account of the last stored day : … one day per night
```

The pipeline compares the strategy's **code fingerprint** (its folder's code and data files and its `parameters`, not comments; the same one backtests record: [Strategies are folders](6-strategies.md#the-code-fingerprint-and-other-code)) with the one the running segment started with. When it differs:

1. the old segment ends at the last stored day;
2. a new segment starts the next trading day, from that day's cash and positions (the cash `set_cash` gives is not used);
3. the new code's `initialize` runs, then it trades from that open.

A segment started before 2026-12-03 recorded its fingerprint the old way. The first night after this change records the new one and the segment goes on: there is nothing to compare it with, so the pipeline doesn't treat it as a change.

> [!WARNING]
> The new segment keeps every position it inherits. Code that only ever changes the stocks it picks (for example with `EqualWeightingPortfolioConstructionModel`, which emits targets only for its own insights) never sells a holding it doesn't know about. To clear them, liquidate on the first day: `self.liquidate()` in a scheduled event, or start over with a new account.

## Where it is kept

```mermaid
flowchart TB
    A["paper/&lt;strategy&gt;/index.json<br/>accounts and their segments"] --> I["paper/&lt;strategy&gt;/a1/index.json<br/>one row per day, totals, statistics"]
    I --> D1["paper/&lt;strategy&gt;/a1/2026-12-30.json"]
    I --> D2["paper/&lt;strategy&gt;/a1/2026-12-31.json<br/>written once"]
```

All in the bucket, next to `results/`, written only by the pipeline (`quantlab/live/paper.py`):

| File | Holds | Changes |
|---|---|---|
| `paper/<strategy>/index.json` | Every account: id, start, end, status, starting cash, its segments (start, end, the day it took over from, code fingerprint, parameters, commit) | Every night |
| `paper/<strategy>/<account>/index.json` | One row per day (cash, equity, SPY, fills, fees, dividends, value traded, log lines, drift), totals, and the statistics and charts so far (computed each night with the same code as a backtest's) | Every night |
| `paper/<strategy>/<account>/<day>.json` | One trading day: cash, holdings, equity, positions (with weight and the day each was first held), the fills at that open, the orders placed for the next open, that day's log, and the code, engine and data versions | Never: written once |

An account's first file is the night before its first trading day: the starting cash and the first orders. Teammates read the files through `/files/paper/…` like the result files; the dashboard reads them through `GET /api/team/strategies/<name>/paper`.

Each night also leaves a run record (`job_runs`, product `paper:<strategy>`), shown on System › Pipeline (Records) and on the tab's "Last night". A night that fails (the strategy raises) changes no stored day: the run is `failed`, the next call 30 minutes later tries again, and the tab shows the error until a night succeeds.

## The Paper trade tab

A paper account and a backtest are the same engine and the same statistics, so the tab shows what a backtest's page shows, from the same components (`web/src/components/results.tsx`): the 8 headline numbers, equity against SPY, drawdown, returns by year, the statistics table, and the Orders and Log tabs. Two headline cells differ: **Today** (the last day's change) instead of the annual return, which means little over a few weeks, and **Trading days** instead of the excess annual return. Under 60 trading days the statistics carry a "short history" note.

Both also have a **Positions** tab (a tab of its own so a long list has the whole window): what the account holds now, and for a backtest what it held at the end (`positions.json` in its run folder; backtests run before 2026-12-02 have none). What only a running account has comes on top: the orders for the next open, the segments (a "Segment" range on the equity chart, and a dashed mark where each one starts), **Days** (each stored day: its fills and its log), and **Last night** (the latest nightly runs). The page fits the window: it never scrolls, its columns and tables scroll inside.

## Try it before you turn it on

```bash
uv run ql admin paper try my_idea --from 2026-10-01
```

It replays the strategy from that day up to the next open, under the paper rules, on your laptop, and stores nothing: you see the equity, the number of fills and the orders it would place tonight. The commands:

| Command | What it does | Who |
|---|---|---|
| `ql admin paper enable <name>` | Turn paper trading on in `config.json`; it runs once merged into `main` | anyone |
| `ql admin paper list` | Strategies with paper on, and their running account | anyone |
| `ql admin paper try <name> --from <day>` | The replay above, nothing stored | anyone |
| `ql admin paper run <name> [--date D]` | One night, as the pipeline runs it. Refused on a laptop with the read-only endpoint | owner |

## Where it lives in the code

| File | What |
|---|---|
| `quantlab/live/paper.py` | Accounts, segments, the nightly step, the files (the commands: `quantlab/cli/paper.py`) |
| `quantlab/engine/paper.py` | The engine side: `PaperBroker` (starts from an inherited account, keeps each day's positions) and the state one replay returns |
| `quantlab/jobs/daily.py` | Step 5 of the pipeline, after the results |
| `quantlab/api/internal/paper.py` | The Paper trade tab's endpoints |
| `web/src/pages/PaperTrade.tsx` | The tab |
| `tests/engine/test_paper.py` | Nights, backfill, a code change, off and on again, drift, a failing strategy |
