import numpy as np
from quantlab.strategy import *

# How many quarters in a row Berkshire kept buying (or selling) the same company, 2008-2023 (research.ipynb part 5d).
BUY_STEPS = ([1, 2, 3], [0.60, 0.33, 0.07])
SELL_STEPS = ([1, 2, 3], [0.65, 0.24, 0.11])


class BuffettStyle(Algorithm):
    """Buffett's long book as research.ipynb found it, with chance standing in for what the accounts can't explain.

    Once a quarter, on a trading day drawn at random within the quarter (the first quarter: the first day):
      sell  a holding kept a year or more that has lagged SPY since its first buy (part 3: he sold laggards, from the
            second year on; not what got expensive, not short-term losers, so there is no stop loss)
      buy   empty places (of `slots`) are filled with companies drawn at random from the cheapest `pool` fraction by
            earnings yield of the `largest` companies (part 2: his buys were cheap big companies, and he bought about
            2% of the cheapest tenth, which no rule found here picks)
      pace  each buy or sell is spread over 1-3 quarters, drawn from his own record (part 5d); once a sale starts it
            runs to the end
      cash  stocks get 1 - `cash_target` of the money, the rest is in `cash_etf` (part 5: about a third). When rising
            prices push the cash share below `cash_target` - `band`, every holding is trimmed back to it at once: that
            stands in for the money Berkshire's businesses kept sending him, which a fixed account doesn't have.
    Random draws (stock, day, pace) come from `seed`. Cash account, no shorts.
    """

    def initialize(self):
        self.set_start_date(2008, 1, 2)                # no end date: the backtest runs to the last day of data
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.slots = self.get_parameter("slots", 20)
        self.largest = self.get_parameter("largest", 500)
        self.pool = self.get_parameter("pool", 0.10)
        self.cash_target = self.get_parameter("cash_target", 1 / 3)
        self.band = self.get_parameter("band", 0.05)
        self.hold_days = self.get_parameter("hold_days", 365)
        self.rng = np.random.default_rng(self.get_parameter("seed", 0))
        self.spy = self.add_equity("SPY").symbol
        etf = self.get_parameter("cash_etf", "SHY")    # "" keeps it as cash (it earns interest once the data has treasury_daily)
        self.cash_etf = self.add_equity(etf).symbol if etf else None
        self.first_buy = {}                            # symbol -> day of its first buy
        self.campaign = {}                             # symbol -> {"side", "steps": steps left}
        self.quarter, self.day_in_quarter, self.trade_day = None, 0, 0
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.daily)

    def daily(self):
        """Count the trading days of the quarter; trade on the one drawn for it. Orders fill at that day's open."""
        quarter = (self.time.year, (self.time.month - 1) // 3)
        if quarter != self.quarter:
            self.trade_day = 0 if self.quarter is None else int(self.rng.integers(0, 60))   # a quarter has 62-64 trading days
            self.quarter, self.day_in_quarter = quarter, 0
        if self.day_in_quarter == self.trade_day:
            self.trade()
        self.day_in_quarter += 1

    def weight(self, symbol) -> float:
        return self.portfolio[symbol].holdings_value / self.portfolio.total_portfolio_value

    def trade(self):
        self.forget_gone()
        f = self.features(names=["earnings_yield"], grid="M")
        if f.empty:
            self.log("the features table has no row for this month; not trading this quarter")
            return
        self.start_sales()
        self.start_buys(f)
        targets = self.step_campaigns()
        stocks = {s: self.weight(s) for s in self.first_buy if s not in targets}
        stocks.update(targets)
        invested = sum(stocks.values())
        if invested > 1 - self.cash_target + self.band:          # cash share below cash_target - band
            scale = (1 - self.cash_target) / invested
            stocks = {s: w * scale for s, w in stocks.items()}
            self.log(f"cash share {1 - invested:.0%}: trimming every holding by {1 - scale:.0%}")
        orders = [PortfolioTarget(s, w) for s, w in stocks.items() if abs(w - self.weight(s)) > 1e-4]
        if self.cash_etf is not None:
            orders.append(PortfolioTarget(self.cash_etf, max(0.0, 0.995 - sum(stocks.values()))))
        self.set_holdings(orders)

    def forget_gone(self):
        """Drop what is no longer held: sold out, delisted, or a buy that never filled."""
        for s in list(self.first_buy):
            c = self.campaign.get(s)
            started = c is None or c["side"] == "sell" or c["done"] > 0
            if self.portfolio[s].quantity == 0 and started:
                self.first_buy.pop(s)
                self.campaign.pop(s, None)

    def start_sales(self):
        """Holdings kept hold_days or more that lag SPY since their first buy start a sale."""
        old = [s for s, d in self.first_buy.items() if s not in self.campaign and (self.time - d).days >= self.hold_days]
        for s in old:
            px = self.history([s, self.spy], self.first_buy[s], self.time)["close"].unstack("symbol")
            if s not in px or px[s].dropna().empty:
                continue
            mine, spy = px[s].dropna(), px[self.spy].dropna()
            gain, spy_gain = mine.iloc[-1] / mine.iloc[0], spy.iloc[-1] / spy.iloc[0]
            if gain < spy_gain:
                steps = int(self.rng.choice(SELL_STEPS[0], p=SELL_STEPS[1]))
                self.campaign[s] = {"side": "sell", "steps": steps, "done": 0}
                self.log(f"sell {s.value} over {steps} quarter(s): {gain - 1:+.0%} since {self.first_buy[s]:%Y-%m}, SPY {spy_gain - 1:+.0%}")

    def start_buys(self, f):
        """Fill empty places from the cheapest pool of the largest companies, drawn at random."""
        empty = self.slots - len(self.first_buy)
        if empty <= 0:
            return
        big = f.dropna(subset=["market_cap", "earnings_yield"]).nlargest(self.largest, "market_cap")
        cheap = big.nlargest(max(1, round(self.pool * len(big))), "earnings_yield")
        cheap = [s for s in cheap.index if s not in self.first_buy]
        for s in self.rng.permutation(len(cheap))[:empty]:
            s = cheap[int(s)]
            steps = int(self.rng.choice(BUY_STEPS[0], p=BUY_STEPS[1]))
            self.first_buy[s] = self.time
            self.campaign[s] = {"side": "buy", "steps": steps, "done": 0}
            self.log(f"buy {s.value} over {steps} quarter(s)")

    def step_campaigns(self) -> dict:
        """Each running buy or sell moves its position 1/steps-left of the way to its goal."""
        place = (1 - self.cash_target) / self.slots
        targets = {}
        for s, c in list(self.campaign.items()):
            if c["steps"] <= 0:                        # a sale already at its goal that hasn't filled yet (no price)
                targets[s] = 0.0
                continue
            now = self.weight(s)
            goal = place if c["side"] == "buy" else 0.0
            targets[s] = now + (goal - now) / c["steps"]
            c["steps"] -= 1
            c["done"] += 1
            if c["steps"] == 0 and c["side"] == "buy":
                self.campaign.pop(s)                   # bought; a sale stays until forget_gone sees it sold out
        return targets
