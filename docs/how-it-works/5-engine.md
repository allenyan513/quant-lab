# The engine: a day in a backtest

The engine walks a strategy forward one trading day at a time, calls your code at fixed moments of each day, and fills your orders by one set of rules. This page gives you the timetable of a day, the fill rules in full, what the statistics mean, and which names of the strategy API work.

## The loop

```mermaid
flowchart LR
    I["initialize()"] --> D["for each trading day<br/>from start to end"]
    D --> T["run that day's<br/>timetable"]
    T --> S["save the day's insights<br/>insights/&lt;date&gt;.json"]
    S --> D
    D -->|after the last day| E["on_end_of_algorithm()<br/>statistics, run folder"]
```

`ql backtest <name>` loads the folder's `main.py`, finds its one `Algorithm` subclass, and calls `initialize()`. The window comes only from your code: `set_start_date(...)`, and `set_end_date(...)` if you want to stop early. With no end date the engine runs to the last day of data and says so in the log. The trading days come from the NYSE calendar, so holidays and half days are skipped and handled.

Before every event the engine moves the clock to the event's time and hands your algorithm a fresh `DataPortal` at that time. Your algorithm never touches the store, so it can't see the future. Why that works: [Point in time](3-point-in-time.md).

> [!NOTE]
> Call `set_start_date(...)` first in `initialize()`. From then on the clock is at 00:00 on the start date, so a `self.history(...)`, `self.features(...)` or `self.add_equity(...)` inside `initialize()` sees only data known before the start. Reading data before `set_start_date` stops the run with an error that says so, because the start isn't known yet.

## Warm-up

A strategy that needs some history before its first trade (an indicator, a counter, "did I rebalance this month") asks for a warm-up in `initialize()`, as in QuantConnect:

```python
def initialize(self):
    self.set_start_date(2024, 3, 4)
    self.spy = self.add_equity("SPY").symbol
    self.set_warm_up(30)                  # the 30 trading days before the start; or timedelta(days=45) for a span of calendar days

def on_data(self, data):
    self.closes.append(data.bars[self.spy].close)   # runs on the warm-up days too
    if self.is_warming_up:
        return                            # no trading yet
    ...

def on_warmup_finished(self):
    self.log("ready")                     # once, at 00:00 on the start date (also with no warm-up)
```

On the warm-up days everything runs as on any other day (universe selection, scheduled events, `on_data`, `on_end_of_day`) except trading: the account neither opens nor closes, and every order is refused (status `INVALID`, "not allowed during warm up" in the order event, one line in the log). Insights from those days are dropped. The account, the equity curve and the statistics start on the start date, as without a warm-up. The log says which days it warmed up on.

On a live day D that the data doesn't reach yet, `on_data` gets D−1's bar at D's close (see [Single-day live mode](#single-day-live-mode)), so the warm-up stops a day earlier and each bar reaches `on_data` once.

## The timetable of a day

```mermaid
flowchart LR
    A["00:00<br/>universe selection<br/>on_securities_changed"] --> B["before 09:30<br/>scheduled events"]
    B --> C["09:30 the open<br/>splits, dividends,<br/>fills"]
    C --> D["09:30–16:00<br/>scheduled events"]
    D --> E["16:00 the close<br/>on_data, then the<br/>four-step framework"]
    E --> F["after the close<br/>scheduled events"]
    F --> G["23:59<br/>on_end_of_day,<br/>mark at the close"]
```

All times are US Eastern. On a half day the close is 13:00.

| Time | What runs | Your data reaches | Notes |
|---|---|---|---|
| 00:00 | Universe selection (`add_universe`), then `on_securities_changed` if the pool changed | the previous close | Runs every trading day by default; `self.universe_settings.schedule.on(...)` changes that |
| before 09:30 | Your scheduled events (`self.schedule.on(...)`), by time | the previous close | Orders placed here fill at **today's** open |
| 09:30 | The open: corporate actions, then pending orders fill | the previous close | Runs just before the first event at 09:30 or later, so an event at exactly 09:30 already sees the fills |
| 09:30–16:00 | Scheduled events | the previous close | Orders fill at the **next** day's open |
| 16:00 | `on_data(slice)` with today's daily bars, then the four-step framework | today's close | Only if your algorithm overrides `on_data` or uses the framework |
| after the close | Scheduled events at or after the close (`before_market_close(0)`, `after_market_close(...)`) | today's close | |
| 23:59 | `on_end_of_day`, then the broker marks holdings at today's close | today's close | |

At the same moment the order is: selection, then `on_data`, then scheduled events in the order you registered them, then `on_end_of_day`. A time rule `every(...)` shorter than 30 minutes counts as 30 minutes: the engine has only daily bars.

This is a real day from a probe strategy on the fake data. It buys 10 SPY at 09:00 on 2020-03-02:

```text
2020-03-02 09:00:00 [LOG] 09:00 event, visible through 2020-02-28
2020-03-02 09:30:00 [LOG] 09:30 event, visible through 2020-02-28, SPY shares 10.0
2020-03-02 16:00:00 [LOG] on_data, visible through 2020-03-02
2020-03-02 16:00:00 [LOG] 16:00 event, visible through 2020-03-02
2020-03-02 23:59:00 [LOG] on_end_of_day SPY
```

The order placed at 09:00 filled at that day's open, and from 16:00 on the algorithm sees that day's close.

## The four-step framework after the close

```mermaid
flowchart TB
    A["Alpha.update()<br/>new insights"] --> C{"did the active<br/>insights change?"}
    C -->|yes, or the model<br/>wants every close| P["Portfolio<br/>new targets"]
    C -->|no| R
    P --> R["Risk<br/>every day: trims targets,<br/>may sell holdings"]
    R --> X{"any targets<br/>left to act on?"}
    X -->|yes| E["Execution<br/>market orders"]
    X -->|no| N["nothing to do"]
    E --> O["orders fill at the<br/>next day's open"]
```

If you call any of `set_alpha`, `set_portfolio_construction`, `add_risk_management`, `set_execution`, `set_universe_selection` or `emit_insights`, the engine runs the framework once a day, at the close, right after your own `on_data`:

1. **Alpha.** Each alpha's `update(algorithm, data)` returns new `Insight`s. Each one gets a start time (now) and an end time (now plus its `period`). Expired insights drop out.
2. **Portfolio** runs only when the active insights changed: a stock's latest direction, `weight` or `confidence` differs from last time, a new `FLAT` arrived, or an `UP` expired. Rebalancing to the same equal weights at every close would only pay fees. A model built with `rebalance=` (`timedelta(days=7)`, `Resolution.DAILY`, or a function of the time that returns the next rebalance time) also runs on that timetable; with `self.settings.rebalance_portfolio_on_insight_changes = False` the timetable is its only trigger, so weights that change every day are traded only weekly. A model with `every_close = True` runs at every close and decides for itself (`TopRankPortfolioConstructionModel` does: a new batch of scores can keep the same directions). It returns targets in **shares**; anything held without an insight gets target 0. Before it runs, the engine looks up the last bar of every stock with an active insight in one query, so pricing them one by one costs nothing; a model that prices only a few of them sets `prefetch_insights = False` and those are looked up as needed (`TopRankPortfolioConstructionModel` does this for its top picks).
3. **Risk** runs every day, even when Portfolio didn't. It sees the new targets (empty on quiet days) and returns the ones to change: `MaximumDrawdownPercentPerSecurity` sells a stock that fell too far below its cost, `TrailingStopRiskManagementModel` one that fell too far below its peak since bought, `MaximumSecurityWeight` caps a target's weight, `MaximumSectorExposureRiskManagementModel` scales a sector down when the new targets would put more than its cap there (by the Morningstar sector known at the time), `MaximumDrawdownPercentPortfolio` sells everything after a drawdown of the whole account.
4. **Execution** turns the remaining targets into orders. `ImmediateExecutionModel` places one market order for "target minus holding minus orders already pending", skipping orders worth less than `self.settings.minimum_order_margin_portfolio_percentage` of the equity (0 by default; a full sale always goes).

Insights you emit with `self.emit_insights(...)` from a scheduled event join the same list and are handed to Portfolio at the next close. The ready-made models and how to pick them: [Write and backtest your first strategy](../tutorials/3-first-strategy.md#2-know-the-four-pieces).

## How an order fills

```mermaid
sequenceDiagram
    participant A as Your algorithm
    participant B as Broker
    participant M as Market data
    A->>B: market_order / set_holdings<br/>(any time of day)
    Note over B: the order waits
    B->>M: next open: raw open price,<br/>previous close, splits today
    M-->>B: prices
    B->>B: checks, slippage, fee
    B-->>A: on_order_event(fill or cancel)
```

There is one set of rules for every backtest. They live in `quantlab/engine/brokerage.py`; changing them changes the engine fingerprint, which flags new backtests as not comparable (see [Strategies are folders](6-strategies.md)).

| Rule | What happens |
|---|---|
| When | An order placed at time t fills at the first open (09:30) after t. Before the open (00:00, 09:00): today's open. Later (intraday, at the close, after the close): the next trading day's open. The data is daily, so there is no price at 10:00: an order placed during market hours (`time_rules.after_market_open(…)`, for example) waits a whole day, and the log says so once |
| Price | The **raw** open (not adjusted for later splits), plus slippage |
| Slippage | Default 5 bps: buys fill 0.05% higher, sells 0.05% lower. Change it per security with `security.set_slippage_model(ConstantSlippageModel(x))` or `NullSlippageModel()`, or for all of them with `self.set_security_initializer(fn)`: `fn` runs once for every security the strategy adds or trades, including stocks a framework strategy trades without adding them and stocks that left its universe |
| Fees | Interactive Brokers' flat rate: $0.005 per share, at least $1, at most 1% of the trade value. `ConstantFeeModel(0)` means no fees |
| Order of fills | Sells before buys, so sale proceeds are in the cash before the buys |
| No open price | The stock is halted or delisted that day: the order is cancelled, with the reason in the log and in `on_order_event` |
| Price guard | The open is 5x or more away from the previous close and there is no split that day: the data is probably wrong, so the order is cancelled. Real data has such prices; without the guard one bad open could buy dozens of times the intended position |
| Sizing | `set_holdings` and `PortfolioTarget.percent` size against 99.75% of total equity, at the latest close you can see, rounded toward zero shares. The 0.25% left over absorbs the gap between that close and the next open |
| Account | A **cash account** by default: no borrowing, no shorts. See [The account](#the-account) |
| Order types | Market orders only. `market_on_open_order` is the same thing (every market order fills at an open anyway). Limit and stop orders raise `NotSupported` |

To set fees or slippage for every stock, use a security initializer:

```python
def initialize(self):
    self.set_security_initializer(lambda s: s.set_fee_model(ConstantFeeModel(0)))
```

## The account

QuantLab's default is a **cash account**, which never borrows. Many backtesters default to a margin account at 2x instead: a strategy that sizes a little too much would quietly run on borrowed money, and the leverage would not show in its returns. Borrowing is something you choose.

```mermaid
flowchart LR
    P["order placed"] --> C{"fits in the cash left<br/>after the orders waiting?<br/>(at the last close, with<br/>slippage and the fee)"}
    C -->|no| X["rejected: INVALID,<br/>insufficient buying power"]
    C -->|yes| W["waits for the open"]
    W --> S["sells fill first"] --> B{"buy still fits<br/>at the open price?"}
    B -->|yes| F["filled"]
    B -->|no| T["cut to the shares<br/>the cash pays for"]
```

- **Placing an order** checks it against buying power. A buy whose estimated cost (shares × the last close you can see, plus slippage and the fee) is more than the cash left after the orders already waiting (their sales add, their buys take) is rejected: status `INVALID`, and "insufficient buying power" in `on_order_event` and the log. A sell that would leave you short is rejected the same way: a cash account can't sell short.
- **At the open** the price can be higher than the close the order was checked at. Sells fill first, then buys. A buy that no longer fits is cut to the whole shares the cash pays for, or cancelled if that is none; the event and the log say so.
- `set_holdings` and `PortfolioTarget.percent` size against 99.75% of equity, so they stay inside the cash. `set_holdings` and `ImmediateExecutionModel` place the orders that shrink a position first, so a rebalance counts its sales before checking its buys.
- **A margin account** is chosen in `initialize`:

  ```python
  self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
  self.add_equity("SPY", leverage=3)     # optional, per stock; the default is 2x
  ```

  Holdings may then reach their leverage: the sum over holdings of |value| ÷ leverage stays within the equity, or the order is rejected. Orders that shrink a position always pass, closing it included (buying back a whole short). Negative cash pays interest (below). Leaving out the account type gives a cash account; `leverage` counts only in a margin account.
- **Shorts** (a worked example: [Sell short](../tutorials/6-long-short.md)) are allowed in a margin account and pay a **borrow fee** for the shares they borrow: 0.5% a year by default (`SHORT_BORROW_RATE`, roughly an easy-to-borrow US stock at IBKR). A hard-to-borrow stock can cost tens of percent a year; set it per stock:

  ```python
  self.add_equity("GME").set_borrow_rate(0.30)                         # 30% a year for this one
  self.set_security_initializer(lambda s: s.set_borrow_rate(0.02))     # or every stock the strategy touches
  ```

  The fee is charged at each close on the shorts held at the previous close: their value then (shares × close) × the rate, for each calendar day since (a weekend counts three), over a 360-day year, like the interest. A short opened and covered at the same open pays nothing, and the night after the last day is not charged. It shows as the `Borrow Fees` statistic. QuantLab has no borrow-rate data, so every stock pays the rate you give it: it does not know which stocks were hard to borrow, or that a broker could refuse or recall a borrow.
- **Maintenance margin and margin calls.** Orders are checked against the leverage when they are placed; after that the market moves. A margin account must keep its equity at or above the **maintenance margin**: the sum over holdings of |value| × the rate, 25% for a long and 30% for a short by default (`MAINTENANCE_MARGIN_LONG`, `MAINTENANCE_MARGIN_SHORT`: the Reg T levels IBKR uses). A volatile stock can be given more:

  ```python
  self.add_equity("TSLA").set_maintenance_margin(0.5)    # 50% of its value, long or short
  ```

  The check runs at each close, after the interest and the borrow fee, as the last thing of the day:

  | At the close | What happens |
  |---|---|
  | Equity − maintenance margin is at least 5% of equity | Nothing |
  | Less than 5% of equity left (still at or above the maintenance margin) | `on_margin_call_warning()` is called. Nothing is sold |
  | Equity below the maintenance margin | A **margin call**: orders waiting that would add to a position are cancelled, and market orders tagged `margin call` are made. They take the holding with the worst unrealized profit first, as few whole shares as bring the maintenance margin down to 90% of equity, then the next holding. Equity at or below zero sells everything |

  The orders fill at the next open like any other order, so a gap overnight can make things worse; the next close checks again. Before they are placed, `on_margin_call(requests)` gets the list (`SubmitOrderRequest(symbol, quantity, tag)`) and returns the list to place, so a strategy can choose what to sell or sell more:

  ```python
  def on_margin_call(self, requests):
      return [SubmitOrderRequest(r.symbol, 2 * r.quantity, "margin call x2") for r in requests]
  ```

  It shows as the `Margin Calls` statistic. A cash account never borrows, so it is never called. Not modelled: moves during the day (a real broker can sell before the close), and house margins that rise in a crash.
- **Interest on cash**, in both accounts: at each close, on the previous close's balance, for each calendar day since (a weekend counts three), over a 360-day year as brokers count, at the rate known at that previous close. The benchmark is the 1-month Treasury yield (the `treasury_daily` table), as IBKR's is close to it. Negative cash (margin accounts only) pays the benchmark + 1.5%: the `Margin Interest` statistic. Positive cash, short-sale proceeds included, earns the benchmark − 0.5%, never below zero: the `Interest Earned` statistic. In 2024 (about 5.3%) $200,000 of idle cash earns about $9,600 a year; in 2021 (about 0.05%) it earns nothing and borrowing costs 1.55%. Data with no `treasury_daily` yet (pulled before 2026-12-18 and not updated since) falls back to the old rule: 6% paid on negative cash (`MARGIN_INTEREST_RATE`), nothing earned. The spreads are `DEBIT_SPREAD` and `CREDIT_SPREAD` in `quantlab/engine/brokerage.py`; IBKR's tiers (lower spreads on large balances, no interest on the first $10,000) are not modelled.
- An account that already has negative cash (a paper account from before these rules) goes on: its buys are rejected until sales bring the cash back above zero.

## Corporate actions and delistings

```mermaid
flowchart LR
    O["the open of day D"] --> S["splits on D:<br/>shares × ratio,<br/>cost ÷ ratio,<br/>pending orders × ratio"]
    S --> V["dividends with ex-date D:<br/>cash += shares × amount<br/>(shorts pay)"]
    V --> F["then fill<br/>pending orders"]
```

- **Splits** apply at the open of the split day, before any fill: a holding of 100 shares in a 2-for-1 split becomes 200 at half the cost, and a pending order for 10 shares becomes 20. Holdings stay whole shares: a split that leaves a fraction (a 5% stock dividend turns 867 shares into 910.35) keeps 910 and pays the 0.35 share in cash at the last close, adjusted for the split, as brokers do. The log says `Split: …`.
- **Dividends** are paid in cash on the ex-date, per share held. They count in the "Dividends" statistic. A dividend at or above the stock's last close is not paid, and the log says `Dividend: … the data must be wrong; not paid`: a real dividend is always below the price before its ex-date, and FMP has a few that are not (WHLR paid $340 a share in 2017 on an $11 stock, by FMP's data). A short would pay it, so one such row could wipe out an account. Since 2026-12-18 the data itself flags such a dividend and leaves it out ([Suspect values and human review](4-daily-pipeline.md#suspect-values-and-human-review)), so the broker never sees it; a dividend judged wrong by a person isn't paid either, whatever its size. The guard stays for data not swept yet.
- **Delisting**: a stock you hold that has no price after the last trading day in its delisting record (the `delistings` table) is sold on the first such day, at its last close, with the usual fee and slippage, and the log says `Delisted: …`. Its pending orders are cancelled. With no record (a halt, a gap in the data) it is kept, valued at its last close, and sold the same way only after 60 trading days in a row with no price. A day whose price a reviewer judged wrong doesn't count: the holding is valued at its last close.

The broker reads open prices and corporate actions from a portal at the close of the day. That is the broker's view of the market, never handed to your algorithm: your algorithm's data still ends at the previous close until 16:00.

## The close and the equity curve

At 23:59, after every event, the broker prices each holding at that day's **raw close** and writes one row: cash, value of holdings, total equity. That series is the equity curve. Before the first order there is no holding, so a strategy that never trades stays at its starting cash (default $100,000; `self.set_cash(...)` changes it).

A close 5× or more away from the holding's last accepted close (adjusted for splits) is held back: the holding keeps its last accepted close, and the log says `the data may be wrong; marked at …`. Real data has such ticks (USDE jumped between $13 and $1 in 2025), and one would move the equity curve, the statistics and risk rules such as maximum drawdown. A close that stays outside that band for 3 closes in a row is taken as a real move.

## Statistics

```mermaid
flowchart LR
    E["equity after<br/>each close"] --> R["daily returns"]
    B["benchmark<br/>(default SPY)<br/>total-return prices"] --> BR["benchmark<br/>returns"]
    R --> S["statistics"]
    BR --> S
    F["fills, fees,<br/>dividends"] --> S
```

A run that placed at least one order gets these (`quantlab/engine/statistics.py`). A year is 252 trading days; the first day's return counts from the starting cash.

| Statistic | Means |
|---|---|
| Total Return | End equity ÷ starting cash − 1 |
| Annual Return | Total growth per year: (end ÷ start) ^ (252 ÷ trading days) − 1 |
| Annual Volatility | Standard deviation of daily returns × √252 |
| Sharpe Ratio | Mean daily return ÷ its standard deviation × √252. The risk-free rate is taken as 0 |
| Max Drawdown | The worst fall from a previous high (the high is at least the starting cash) |
| Turnover (Annual) | Value traded ÷ average equity ÷ years. 300% means the portfolio was replaced about three times a year |
| Fills | Number of filled orders (delisting sales not counted) |
| Fees, Dividends, End Equity | In dollars |
| Margin Interest | Interest paid on borrowed cash, in dollars (margin accounts only, when there was any) |
| Interest Earned | Interest earned on positive cash, in dollars (when there was any: none in years when the 1-month Treasury yield was below 0.5%) |
| Borrow Fees | Borrow fees paid on shorts, in dollars (when there were any) |
| Margin Calls | Closes that ended below the maintenance margin (margin accounts only, when there were any) |
| Max Exposure, Average Exposure | Holdings ÷ equity after each close (shorts count negative). Above 100% means the strategy held more than its equity, on borrowed cash |
| Max Gross Exposure, Average Gross Exposure | (Long + \|short\|) ÷ equity after each close: how much was at work on both sides. 100% long and 50% short is 50% net but 150% gross. Only for a run that held a short |
| Average Long Exposure, Average Short Exposure | Long ÷ equity and \|short\| ÷ equity, averaged over the closes. Only for a run that held a short |
| Long P&L, Short P&L, Interest P&L | Which side made the money, in dollars; the three add up to end equity − starting cash. A side's profit is the change in its value plus the cash it brought in or paid: fills and their fees, dividends (a short pays them) and, for the short side, borrow fees. A fill that takes a holding across zero counts the shares that close the old position on its side, the rest on the new one. Interest P&L is interest earned on cash less margin interest. Only for a run that held a short |
| Days With Negative Cash | Trading days that ended with cash below zero |
| Benchmark Return, Benchmark Annual Return | The same for the benchmark (`set_benchmark`, default SPY), with dividends reinvested, from the close before the first day |
| Excess Annual Return | Annual Return − Benchmark Annual Return |
| Beta | How much the strategy moved with the benchmark: cov(r − rf, b − rf) ÷ var(b − rf) over daily returns, rf being the 1-month Treasury yield known the close before ÷ 252 (0 without `treasury_daily`). 1 moves like the benchmark, 0 does not follow it, below 0 moves against it |
| Alpha (Annual) | The yearly return the benchmark does not explain: 252 × mean((r − rf) − beta × (b − rf)). A strategy that is only a cheaper or bigger bet on the market has alpha near 0, however high its return |

Every run also adds `Insight Days` (days with insights), `Elapsed` and `Peak Memory`, and anything you set with `self.set_runtime_statistic(name, value)`. A strategy that only emits insights and never orders gets no trading statistics and no `equity.csv`.

> [!NOTE]
> The whole window counts, including days before your data starts. On the fake data (2019–2024), `momentum_framework` starts in 2015, so its annual return is spread over ten years, four of them in cash. Start the window where your data and features start.

## The run folder

Each run writes `<data dir>/runs/<run id>/`. The run id is the UTC start time plus six random characters, like `20261202T154959-30e305`.

| File | What it holds |
|---|---|
| `run.json` | Name, parameters, window, code and data version, status (`running`, then `completed` or `failed`), statistics, error, and `"data"`: which data the run read (`version`, `created_at` of that version, and `sources`, such as `["FMP", "Ken French Data Library", "exchange_calendars (XNYS)"]`, from each table's `TableSpec.source`) |
| `log.txt` | One line per message: `2023-07-05 09:30:00 [LOG] …`, the time being the algorithm's clock. Your `self.log`, `self.debug`, `self.error`, and the engine's own notes |
| `equity.csv` | `day, cash, holdings, equity, benchmark`: one row per trading day. A run that held a short also has `long` and `short` (negative), and `holdings` = `long` + `short`; and `long_pnl`, `short_pnl`, `interest_pnl`, each side's profit since the start (they add up to `equity` − starting cash) |
| `trades.csv` | `day, order_id, symbol, sid, quantity, price, fee, tag`: every fill |
| `positions.json` | The holdings at the last day's close, as a paper day has them: `day, cash, equity` and per holding `symbol, quantity, avg_price, price, value, weight, since`. The positions table in `report.html` |
| `insights/<date>.json` | The insights issued that day: `as_of`, `data_through` (the last close they could see) and one row per insight |
| `charts/<name>.json` | `Equity` and `Drawdown` from the engine, plus your `self.plot(...)` series |
| `objects/` | What your algorithm wrote with `self.object_store`. Reads look here first, then in the strategy's shared `<data dir>/objects/<name>/` |
| `objects/models/<name>/<day>.pkl`, `.json` | Models the strategy trained ([Training a model inside a backtest](#training-a-model-inside-a-backtest)); the `.pkl` files are never uploaded |
| `training_evaluation.json` | Only when the strategy trained models: each model in sample against out of sample |
| `evaluation.json` | Only with `--evaluate`: the ruler's verdict on your insights ([Research tools](8-research-tools.md#grading-a-backtest)) |

If your code raises, the run is `failed`, the error and the last lines of the log are printed, and whatever was written stays. A `NotSupported` error is recorded and then raised, so you see exactly which call to change.

## Training a model inside a backtest

A strategy can train its own machine-learning model while the backtest runs, for example once a year, and score stocks with the newest model. The engine makes sure each model learns only from answers that were already known on its training day.

```mermaid
flowchart LR
    K["Rows with a known answer:<br/>rating days up to V − h"] -->|training_data| M["Train on day T<br/>(V = the last close)"]
    U["The newest h rating days:<br/>answer not known yet"] -.->|left out| M
    M -->|models.save| S["Model file<br/>objects/models/lgbm/T.pkl"]
    S -->|models.latest| P["Score each day<br/>until the next training"]
```

In plain words: a model learns from examples, and an example is "a stock's features on day D" together with "how the stock did over the next h trading days". On day T you can't know how a stock did over days that haven't happened yet, so the newest h rating days have no answer and are left out. `self.training_data` makes that cut for you through the point-in-time portal, the same cut as rolling training in research. The model then scores the days after T, which it never saw: every score is out of sample, as if you had really run it back then.

```python title="the shape of it (strategies/short_7d_wf/main.py is the full example)"
def initialize(self):
    spy = self.add_equity("SPY", Resolution.DAILY).symbol
    self.train(self.date_rules.year_start(spy), self.time_rules.at(9, 0), self.retrain)   # every January, before the open
    self.schedule.on(self.date_rules.every_day(spy), self.time_rules.at(9, 0), self.rank)

def retrain(self):
    data = self.training_data(FEATURES, Label.forward_rank(7), grid="D", first="2008-01-02", every=5)
    model = lightgbm.train(PARAMS, lightgbm.Dataset(data.x, data.y), 300)
    self.models.save("lgbm", model, data)       # kept in this run, with a description of what it learned from

def rank(self):
    model = self.models.latest("lgbm")          # the newest model
    ...                                         # score today's features, emit_insights
```

| Piece | What it does |
|---|---|
| `self.train(date_rule, time_rule, fn)` | The same as `self.schedule.training(...)`. Runs `fn` at that time, before your other events at the same time, so a model trained at 09:00 already scores at 09:00. `self.train(fn)` inside `initialize` runs on the first trading day at 00:00 |
| `self.training_data(names, label, grid, first, every)` | The rows a model may learn from now: `x` (features, indexed by date and stock), `y` (the answer), `fwd` (the raw return). `Label.forward_rank(h)`: the stock's rank (0 to 1) by its return over the next h trading days; `Label.forward_return(h)`: that return itself. `every=5` keeps one rating day in five, because neighbouring days' answers overlap almost entirely |
| `self.models.save(name, model, data)` | Pickles the model to `objects/models/<name>/<day>.pkl`, writes `<day>.json` (features, label, rows, first and last rating day, the last visible close) and adds a row to `run.json`'s `"training"` |
| `self.models.latest(name)`, `name in self.models` | The newest saved model, and whether there is one yet |

After the run, `ql backtest` compares each model in sample (re-scoring the rows it learned from) with out of sample (the days it really scored), on the 7-day ruler: the share of the top 10% by score that beat the day's median stock, minus 50%, in percentage points. It also writes `training_evaluation.json`. On the fake data there are too few days to measure, so it prints dashes:

```text
Trained models: in sample (the rows it learned from) against out of sample (the days it then scored), top 10% beating the median stock, pp
  2024-12-02  learned 2024-11-18 to 2024-11-18  in -  out -
  all days out of sample: - over 0 days
```

A big drop from "in" to "out" means the model memorised its training years instead of learning something that carries over.

> [!IMPORTANT]
> **Backtests only.** In live mode (the daily pipeline) `self.train` raises: a strategy with daily outputs scores with a frozen model (`strategies/<name>/model_<version>.py`, one per version; a trained one checked by sha256), through `self.model(version)`. A backtest that starts on or before such a model's `TRAINED_THROUGH` day gets an **In-Sample Model** line in its statistics and a note in the log, because the model has seen those answers.

> [!NOTE]
> The `.pkl` model files stay on your laptop: the run folder's upload skips them and sends only their `.json` descriptions. `lightgbm` is a laptop (development) dependency.

## Single-day live mode

```mermaid
flowchart LR
    D["day D = the next<br/>trading day due"] --> R["run the strategy<br/>start = end = D,<br/>live_mode = True"]
    R --> Z["00:00 and 09:00 events run;<br/>no bar for D yet, so no open,<br/>no on_data, no framework"]
    Z --> I["insights/D.json"]
    I -->|the daily pipeline only| P["result file<br/>results/&lt;name&gt;/D.json"]
```

`ql admin results try <name>` runs one day the way the daily pipeline does for a strategy with outputs on. The day defaults to the next trading day that is due a result, so the data stops at the close before it.

- The start date in your code is ignored (the log says so); start and end are both D.
- D has no daily bar yet, so there is no open, no close, no `on_data`, no `on_end_of_day`, and **no four-step framework** (it runs at the close). Orders are placed but never fill.
- Scheduled events still run. That is why the strategies with outputs (`long_12m`, `short_7d`) score stocks in a scheduled event at 09:00 and hand them over with `self.emit_insights(...)`: their insights exist on a live day.
- `self.live_mode` is `True`, and `self.object_store` reads and writes the strategy's shared folder directly.
- `ql admin results try` publishes nothing and records nothing: the result stays in the run folder. The daily pipeline does the same run and wraps `insights/<D>.json` into the strategy's result file. How: [Strategies are folders](6-strategies.md#daily-result-files).

On the fake data, whose last day is 2024-12-31:

```bash
uv run ql admin results try long_12m --date 2025-01-02
```

```text
✓ Live day completed  20261202T155038-cd3b51

  Last Day      2025-01-02
  Insight Days           1
  …
```

and its `log.txt`:

```text
2025-01-02 00:00:00 [LOG] Engine: ignoring the start date 2008-01-01 set in the algorithm; using 2025-01-02 as passed in
2025-01-02 09:00:00 [LOG] 2025-01-02 v5: universe 75, scored 73
```

A strategy whose insights come from `on_data` or an `AlphaModel` (like the `ml` template of `ql new`) works on a live day too. D has no bar yet, so `on_data` runs once with the last bar, D−1's, and the log says so:

```text
2025-01-02 00:00:00 [LOG] Engine: data ends on 2024-12-31; no daily bar for 2025-01-02 yet, so on_data runs with 2024-12-31's bar and on_end_of_day is skipped
```

What it emits is what a backtest emits at D−1's close, filed under D, the day it is for. A strategy that scores in a scheduled event at 09:00 has no such shift: its backtest and its live day both file under D what it saw through D−1.

## A live session

Live trading (on either broker) runs a strategy the way QuantConnect runs a live algorithm (2026-12-20): **one process keeps the strategy in memory** and moves it one day forward each time the data gains a day. The days are the engine's own, the same code a backtest runs, so a strategy needs nothing special to keep what it remembers (a counter, the month it last rebalanced, the four-step framework's state, a trained model). The engine side is `LiveSession` in `quantlab/engine/api.py`; a `ql paper` node holds one ([Paper trading](11-live-trading.md)), and so does a `ql live` node, whose opens are a real broker's ([Live trading](13-ibkr.md)).

```mermaid
flowchart LR
    B["begin():<br/>initialize, warm-up,<br/>day 1's events before the open"] --> W(["wait for<br/>the data"])
    W -->|"the data reaches the day"| A["advance(store):<br/>the open (orders fill), the day's events,<br/>the close, then the next day's<br/>events before its open"]
    A --> W
    A -.->|"stop"| C["close():<br/>on_end_of_algorithm"]
```

```python
session = open_live("strategies/rsi_dip", store=store, day=D, account=None, objects_dir=objects)   # a new account
state = session.advance(newer_store)      # once for each day the data has; state: the account, the fills, the orders waiting
session.close()
```

A backtest splits each day at the open in the same two halves, so a session advanced day by day gives the fills and the equity of a backtest of the same days, for every strategy in `strategies/` (`tests/engine/test_live_session.py`). If the data has several new days (a laptop that slept), one `advance` per day catches up with the same result.

### A restart

A session that ends (the process stopped, the code changed) is not picked up again. A new one starts fresh on the account the old one left (`resume=True`), as QuantConnect redeploys:

```mermaid
flowchart LR
    I["initialize()<br/>account seeded"] --> W["warm-up: set_warm_up's days,<br/>then the day's events before the open<br/>(orders and cancels refused)"]
    W --> F["on_warmup_finished()<br/>at the day's open"]
    F --> T["from the open: the orders left<br/>fill, on_order_event, the close"]
```

The account comes in at the close before the day, with the orders it left for the day's open: the morning that placed them is replayed as warm-up and places nothing again. What the strategy kept in memory is gone: it rebuilds what it can from `set_warm_up` and from its object store (the strategy's own folder, which lives on). Order ids go on from the last session. A real broker's account comes in as it is now (`opened=True`): that open is then not simulated. `live_run` is one such day, begun and closed at once (`tests/engine/test_live_run.py`).

## Which names work

```mermaid
flowchart LR
    C["your call"] --> K{"in QuantLab?"}
    K -->|yes| W["works"]
    K -->|"listed as not built"| N["NotSupported:<br/>names the call"]
    K -->|unknown name| A["AttributeError"]
```

Names and arguments are snake_case, and strategies start with `from quantlab.strategy import *`, which also gives you `pd`, `np`, `datetime`, `timedelta` and `math`. A name that isn't built yet raises `NotSupported` with the name, so you know it is missing rather than misspelled.

| Works | Raises `NotSupported` |
|---|---|
| `initialize`, `on_data`, `on_securities_changed`, `on_end_of_day`, `on_end_of_algorithm`, `on_order_event`, `on_margin_call`, `on_margin_call_warning` | Callbacks `on_splits`, `on_dividends`, `on_delistings`, brokerage events |
| `set_start_date`, `set_end_date`, `set_cash`, `set_benchmark`, `set_brokerage_model` (cash or margin account), `set_warm_up` (daily bars), `is_warming_up`, `on_warmup_finished`, `get_parameter`, `quit` | `warm_up`, `set_fill_model`, `set_buying_power_model`, margin and settlement models |
| `add_equity` (daily, with `leverage`), `add_universe(function)`, `fundamentals`, `history`, `self.symbol(...)` | Minute or hour bars; options, futures, forex, crypto, CFDs, indexes, custom data (`add_data`) |
| `schedule.on` with `date_rules` (`every_day`, `every`, `on`, `week_start`/`week_end`, `month_start`/`month_end`, `year_start`/`year_end`) and `time_rules` (`at`, `midnight`, `noon`, `before_market_open`, `after_market_open`, `before_market_close`, `after_market_close`, `every`) | `date_rules.today` and `time_rules.now` (live trading only) |
| `market_order`, `market_on_open_order`, `order`, `set_holdings`, `liquidate`, `calculate_order_quantity`, `portfolio`, `transactions` | `limit_order`, `stop_market_order`, `stop_limit_order`, `trailing_stop_order`, `market_on_close_order`, combo orders |
| The four-step framework and its ready-made models; `emit_insights`; `train` and `schedule.training` (backtests only) | `insight_manager`, `insights` |
| Per-security `set_fee_model` / `set_slippage_model`, `set_security_initializer` | Indicator helpers: `sma`, `ema`, `rsi`, `macd`, `bb`, `atr` and the rest; consolidators |
| `log`, `debug`, `error`, `plot`, `record`, `set_runtime_statistic`, `object_store`, `notify` (writes to the log) | `set_time_zone` other than New York |

A few names are QuantLab's own: `self.features(...)` (the feature library: [The feature library](7-features.md)), `self.mine(...)` (your own tables), `self.model(version)` (a model file `model_<version>.py` from a strategy folder), `self.training_data(...)` and `self.models` (training inside a backtest), `self.portal_visible_through` (the last close you can see), `TopRankPortfolioConstructionModel` and `MaximumSecurityWeight`.

In notebooks, `ResearchBook()` gives you the same `history` and `fundamentals` with the clock just after the last close; it can't place orders.

## Try it

On the fake data (see [Set up](../tutorials/1-setup.md) or make your own with `ql admin data fake <dir>`):

```bash
QUANTLAB_ENV_FILE= QUANTLAB_DATA=<fake-data-dir> uv run ql backtest momentum_framework
```

```text
✓ Backtest completed  20261203T002932-4aaeae

  Total Return                 52.63%
  Annual Return                 4.33%
  Annual Volatility            11.61%
  Sharpe Ratio                   0.42
  Max Drawdown                -40.79%
  Turnover (Annual)           298.66%
  Fills                          1427
  Fees                         $6,356
  Dividends                    $2,716
  End Equity               $1,526,324
  Benchmark Return             45.98%
  Benchmark Annual Return       3.86%
  Excess Annual Return          0.46%
  Insight Days                     59
  Elapsed                        17 s
  Peak Memory                  202 MB

  Folder  …/fake/runs/20261203T002932-4aaeae/
```

Its `log.txt` shows two rules at work. The fake data starts in 2020, so SPY has no security on the start date and is taken from the end of the data (only which security it is; its prices come day by day). And one company in the fake data is delisted in mid-2023.

```text
2015-01-01 00:00:00 [LOG] Engine: no security has the ticker SPY on 2015-01-01; using the one that has it at the end of the data, from its first day with a price
2015-01-01 00:00:00 [LOG] Engine: no end date; running to the last day of data, 2024-12-31
2023-07-03 23:59:00 [LOG] Delisted: C008: its last trading day was 2023-06-30; selling 1693 shares at the last close 24.4428
2023-07-03 23:59:00 [LOG] Order 1013 (C008 +106): delisted; order canceled
```

A run stays on your laptop: nothing is uploaded ([Strategies are folders](6-strategies.md#where-a-backtest-is-kept)).

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/engine/loop.py` | The day loop, the open and the close, live-day rules, `equity.csv`, `trades.csv` and `positions.json` |
| `quantlab/engine/clock.py` | The timetable of a day and the order of events at the same time |
| `quantlab/engine/schedule.py` | `date_rules`, `time_rules`, `schedule.on` |
| `quantlab/engine/context.py` | The clock, the portal at each event's time, `features()` |
| `quantlab/engine/framework.py` | `Insight`, the four-step framework and its ready-made models |
| `quantlab/engine/brokerage.py` | Orders, fills, fees, slippage, splits, dividends, delistings |
| `quantlab/engine/statistics.py` | The statistics and the Equity and Drawdown charts |
| `quantlab/engine/results.py` | The run folder: `run.json`, `log.txt`, `charts/`, `insights/` |
| `quantlab/engine/api.py` | `run_algorithm`: loading a strategy folder and running it |
| `quantlab/cli/backtest.py` | `ql backtest`, `ql admin backtest` |
| `quantlab/cli/results.py` | `ql admin results try` (and the other `ql admin results` commands) |
| `quantlab/engine/report.py` | `report.html` in each backtest's run folder |
| `quantlab/engine/unsupported.py` | Every name that raises `NotSupported` |
| `quantlab/engine/exports.py` | What `from quantlab.strategy import *` gives you |
| `tests/engine/test_timeline.py`, `tests/engine/test_trading.py` | The tests that pin the timetable and the fill rules down |
