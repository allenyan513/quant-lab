# Sell short: a long-short strategy

You will backtest a strategy that buys the stocks with the strongest momentum and sells short the weakest. You'll see what shorting costs and when a margin call comes, and how to read the exposure of a book that holds both sides.

> [!TIP]
> **You get:** three backtests of `strategies/long_short_momentum/` (long-short, long only, market neutral), and you will know how to read their exposure, borrow fees and margin calls.
>
> **You need:** [tutorial 3](3-first-strategy.md) done: a strategy that backtests, and the data pulled.

## 1. Run the example

```bash
uv run ql backtest long_short_momentum
```

On the first trading day of each month the strategy ranks the 500 largest stocks by 12-1 month momentum (the return over the last 12 months, leaving out the latest month). It buys the 20 strongest for 100% of the equity and sells short the 20 weakest for 50%. The whole strategy is about 40 lines; the part that trades is:

```python
momentum = f.nlargest(self.pool, "log_cap")["momentum_12_1"]          # the 500 largest stocks' momentum
winners, losers = momentum.nlargest(self.top), momentum.nsmallest(self.top)
targets = [PortfolioTarget(s, self.long_weight / self.top) for s in winners.index]       # +5% each
targets += [PortfolioTarget(s, -self.short_weight / self.top) for s in losers.index]     # −2.5% each: a negative weight is a short
self.set_holdings(targets, liquidate_existing_holdings=True)
```

From January 2015 to December 2026 it made 18.3% a year, against 12.9% for SPY. The numbers by year and what to keep in mind are in the strategy's `strategies/long_short_momentum/README.md`.

## 2. Shorting needs a margin account

A new strategy has a **cash account**, which cannot sell short or borrow. Try it: comment out the `set_brokerage_model` line in `initialize` and run again. Every short is rejected when it is placed, and the log says why:

```
Order 21 (TDW -769): a cash account cannot sell short (it would hold -769 shares of TDW after the orders waiting); use set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN) to short
```

The example chooses a margin account in `initialize`:

```python
self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
```

A margin account lets the holdings reach 2x the equity (`add_equity(..., leverage=3)` changes that per stock). That limit counts both sides: 100% long and 50% short use 150%, within it. Put the line back before you go on.

## 3. What a short costs

Selling short means borrowing shares and selling them; you buy them back later. While you hold a short, you pay two things the long-only strategies never see:

| Cost | How QuantLab charges it | In the example, 2015–2026 |
|---|---|---|
| **Borrow fee** | At each close, on the shorts held at the previous close: their value × the rate (0.5% a year by default) for each calendar day since, over a 360-day year | $71,472 (`Borrow Fees`) |
| **Dividends** | A short pays every dividend of its stock on the ex-date: the `Dividends` statistic goes down | −$98,520 (`Dividends`), against +$159,849 for the same picks held long only |

Together that is about 1.4% of the equity a year. Something comes back too: selling short brings in cash, and positive cash earns the 1-month Treasury yield less 0.5% (`Interest Earned`, $387,890 here; nothing in the years of near-zero rates). QuantLab has no borrow-rate data, so every stock pays the rate you give it. The weakest stocks are often hard to borrow and cost far more; try 5% a year for every stock:

```python
self.set_security_initializer(lambda s: s.set_borrow_rate(0.05))      # add to initialize
```

## 4. Read the exposure

A run that held a short gets four more statistics, and its report draws Gross, Long and Short instead of one line:

```
  Average Exposure              49.98%      net: long − short, ÷ equity
  Max Gross Exposure           206.47%
  Average Gross Exposure       149.36%      long + |short|, ÷ equity: how much is at work
  Average Long Exposure         99.67%
  Average Short Exposure        49.69%
```

The net exposure alone would hide the book: 100% long and 50% short shows as 50%, the same as a strategy half in cash. The gross exposure is what can lose money. When the longs fall and the shorts rise on the same day, you lose on 150% of your equity, not on 50%. `equity.csv` has the two sides per day in its `long` and `short` columns.

## 5. Which side made the money?

Three more statistics split the profit, and the report draws them as lines ("Which side made the money?"):

```
  Long P&L                 $6,538,038
  Short P&L                 $-523,850      the shorts lost money overall
  Interest P&L               $387,890      interest on the cash the shorts brought in
  Beta                           0.68      every run gets these two
  Alpha (Annual)               12.41%
```

The three add up to the profit ($6,402,077 on $1,000,000). Each side counts its own fills and fees, the dividends it got or paid, and for the short side the borrow fees; `equity.csv` has them per day in `long_pnl`, `short_pnl` and `interest_pnl`.

The short side lost $523,850 over twelve years, yet the strategy beat its long-only twin (18.3% a year against 16.7%). Look at the years: the shorts made 53% of the equity in 2022, when the market fell, and lost a little most other years. That one year left the account far ahead of the long-only one going into the 2023–2026 rally, and the longs compounded on a bigger base. In dollars the losses came late, on a bigger account, which is why the total is negative.

**Beta** says how much the strategy moved with SPY: 1.32 long only, 0.68 here, 0.07 for the market-neutral version. **Alpha** is the yearly return that beta × SPY does not explain: 4.1% long only, 12.4% here. It is worked out from daily averages, so for a strategy this volatile it reads higher than the annual return less the market's share; compare it between versions of one strategy rather than read it as money.

## 6. Margin calls

The leverage is checked when an order is placed. After that the market moves, and a margin account must keep its equity above its **maintenance margin**: 25% of the value of the longs plus 30% of the shorts. At each close:

- with less than 5% of equity to spare, `on_margin_call_warning()` is called;
- below it, there is a **margin call**. The engine makes orders that sell the worst losers first (or buy back the worst shorts) until the requirement is back under 90% of equity. `on_margin_call(requests)` gets them and returns the ones to place, and they fill at the next open.

The example only logs both. The default run never got a call, and neither does the market-neutral one (`--param short_weight=1`, gross 200%): with the default rates it needs only 55% of its equity. Brokers ask more for volatile stocks. Add this line to `initialize`, before the `add_equity` line, to require 35% on every stock:

```python
self.set_security_initializer(lambda s: s.set_maintenance_margin(0.35))
```

and run the market-neutral version:

```bash
uv run ql backtest long_short_momentum --param short_weight=1
```

Now there are 7 margin calls. The first comes at the close of 2020-06-05, when the beaten-down stocks it was short (cruise lines, oil) rebounded hard:

```
Margin call on 2020-06-05: equity $886,791.78 is below the maintenance margin $948,825.23; +3845 CCL, +5578 ANGI, +1649 OKE, … at the next open
```

The `Margin Calls` statistic counts them. Take the line out again when you are done. To choose what is sold yourself, change the requests in `on_margin_call`: return a list of `SubmitOrderRequest(symbol, quantity, tag)`.

## If something goes wrong

- **A sudden loss with no trade that day.** Read `log.txt` for that day. A dividend that is wrong in the data used to be charged to the short in full. The engine now refuses one at or above the stock's price (`Dividend: … the data must be wrong; not paid`), but a smaller bad one still goes through.
- **`insufficient buying power` on a short.** The orders would take the holdings past their leverage: check `long_weight + short_weight` against the leverage, and remember that the longs are bought and the shorts sold at the next open, at prices that may have moved.
- **Margin calls every few days.** The book is too large for the stocks' moves; lower `short_weight` or `long_weight`, or give volatile stocks a higher maintenance margin with `set_maintenance_margin(0.5)`.

## Next

[The engine](../how-it-works/5-engine.md), section "The account": every rule for cash, margin, borrow fees and margin calls.
