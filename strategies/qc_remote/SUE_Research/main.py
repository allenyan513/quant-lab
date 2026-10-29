# region imports
from AlgorithmImports import *
# endregion
"""SUE_Research v2 - P10.5's winner (qf strategies/sue_large_caps.py) on QuantConnect.

Among $10B+ US companies, hold the best fifth by SUE within each sector,
equal weight, rebalanced at every month-end close.

v2 adds the free signal and makes it the default (v1 was Estimize only, which
costs $79 a month). Parameter `signal`:

  morningstar (free) - SUE without analysts (Foster, Olsen & Shevlin 1984):
      (this quarter's net income - the same quarter a year before)
      / std of that year-on-year change over the last 8 quarters (6+ needed).
      Net income rather than EPS, so a stock split cannot look like an earnings
      collapse; dividing by the std removes the scale either way. A quarter
      counts from the day Morningstar shows it, for 120 days. Needs 3 years of
      quarters, so the algorithm warms up that long before the first decision.
      NOT P10's signal: P10 measures the beat against analysts, this one the
      change against last year. A good result here does not prove P10.

  estimize ($79 a month, needs the EstimizeRelease subscription) - P10's signal:
      (actual EPS - Wall Street consensus EPS) / share price before the release.
      A release counts from the session after its date (P10's known_after) for 120 days.

Both: a company without a SUE sits in its sector's middle (P10: missing = 0 on
the centred rank); fifths are cut within each Morningstar sector among the
$10B+ companies (groups of 10+); 5 bps of traded value, P10's $10B+ cost tier.

Not the same as P10, on purpose or forced:
    - data: Morningstar caps and sectors instead of FMP.
    - P10 ranked SUE within each sector across ALL eligible companies, then cut
      the $10B+ fifths. Ranking within the $10B+ alone picks the same names (one
      rank is a monotone function of the other); only where a missing SUE sits differs.
    - orders: market-on-close on the month's last session, sized at the prior close.

P10 final test (returns 2023-02 .. 2026-09, 44 months, after costs), to compare with:
    Q5 +18.3% a year, equal-weighted $10B+ benchmark +11.7% a year,
    active +0.51% a month (NW t 2.9), ahead in 70% of months, turnover 332% a year.

Parameters: signal, start, end (YYYY-MM-DD, the first decision is the month-end
after start), estimate (estimize only: wallstreet | estimize), cost_bps.
start=2012-01-20 runs the years P10 never saw.
"""

SIGNALS = ("morningstar", "estimize")
MIN_MCAP = 10e9
WATCH_MCAP = 7e9          # subscribe a buffer below the line, so a company crossing it is ready
RECORD_MCAP = 2e9         # morningstar: keep quarters from here up, so a company growing past $10B has its history
TOP = 0.2
MIN_GROUP = 10
MAX_AGE_DAYS = 120
QUARTERS = 8              # morningstar: the std window, as Foster, Olsen & Shevlin
MIN_QUARTERS = 6


class BpsFeeModel(FeeModel):
    """A flat share of traded value, like qf's SizeTier costs."""

    def __init__(self, bps):
        super().__init__()
        self._rate = bps / 1e4

    def get_order_fee(self, parameters):
        value = parameters.order.absolute_quantity * parameters.security.price
        return OrderFee(CashAmount(value * self._rate, "USD"))


class SueResearch(QCAlgorithm):

    def initialize(self):
        self.set_start_date(*self._date("start", "2012-01-20"))
        self.set_end_date(*self._date("end", "2022-10-02"))
        self.set_cash(1_000_000)
        self._signal = self.get_parameter("signal", "morningstar")
        if self._signal not in SIGNALS:
            raise ValueError(f"signal must be one of {SIGNALS}, not {self._signal!r}")
        self._estimate = self.get_parameter("estimate", "wallstreet")
        bps = float(self.get_parameter("cost_bps", 5))
        self.set_security_initializer(lambda s: s.set_fee_model(BpsFeeModel(bps)))

        self._spy = self.add_equity("SPY", Resolution.DAILY).symbol
        self.set_benchmark(self._spy)
        # RAW prices: Estimize EPS is per share as reported, so the price beside it must be too.
        self.universe_settings.resolution = Resolution.DAILY
        self.universe_settings.data_normalization_mode = DataNormalizationMode.RAW
        self.add_universe(self._select)
        if self._signal == "morningstar":
            self.set_warm_up(timedelta(days=365 * 3 + MAX_AGE_DAYS))

        self._snap = {}        # equity -> (mcap, sector, price) from the latest selection
        self._quarters = {}    # morningstar: equity -> {quarter end: (net income, first seen)}
        self._release = {}     # estimize: EstimizeRelease symbol -> equity
        self._release_of = {}  # estimize: equity -> EstimizeRelease symbol
        self._sue = {}         # estimize: equity -> (release date, SUE)
        self._decided = None   # the last decision: (date, $10B+ companies, coverage, turnover)
        self._last = None      # month start: (portfolio value, SPY price, decision)
        self._rows = []        # one per month

        self.schedule.on(self.date_rules.month_end(self._spy),
                         self.time_rules.before_market_close(self._spy, 20), self._rebalance)
        self.schedule.on(self.date_rules.month_start(self._spy),
                         self.time_rules.after_market_open(self._spy, 1), self._book)

    def _date(self, name, default):
        y, m, d = self.get_parameter(name, default).split("-")
        return int(y), int(m), int(d)

    # -- universe: $7B+ with a sector, refreshed over the month's last week ----
    def _select(self, fundamental):
        if self._snap and self.time.day < 24:
            return Universe.UNCHANGED
        snap = {}
        for f in fundamental:
            if not f.has_fundamental_data or f.price < 1:
                continue
            mcap = f.market_cap
            if self._signal == "morningstar" and mcap >= RECORD_MCAP:
                self._record(f)
            sector = f.asset_classification.morningstar_sector_code
            if mcap >= WATCH_MCAP and sector > 0:
                snap[f.symbol] = (mcap, sector, f.price)
        self._snap = snap
        return list(snap)

    def on_securities_changed(self, changes):
        if self._signal != "estimize":
            return
        for security in changes.added_securities:
            s = security.symbol
            if s.security_type != SecurityType.EQUITY or s == self._spy or s in self._release_of:
                continue
            rel = self.add_data(EstimizeRelease, s).symbol
            self._release[rel], self._release_of[s] = s, rel
            self._seed(rel, s)
        for security in changes.removed_securities:
            rel = self._release_of.pop(security.symbol, None)
            if rel is not None:
                self.remove_security(rel)
                self._release.pop(rel, None)
                self._sue.pop(security.symbol, None)

    # -- SUE, morningstar: quarters as Morningstar shows them, kept from the first sighting --
    def _record(self, f):
        statements = f.financial_statements
        end = statements.period_ending_date.three_months
        income = statements.income_statement.net_income.three_months
        if end.year < 1900 or income != income:          # no value: DateTime.MinValue / NaN
            return
        q = self._quarters.setdefault(f.symbol, {})
        if end.date() not in q:                          # a later restatement is not what was known then
            q[end.date()] = (float(income), self.time.date())
            if len(q) > 16:
                del q[min(q)]

    def _morningstar_sue(self, s, today):
        q = self._quarters.get(s)
        if not q:
            return None
        ends = sorted(q)
        if (today - q[ends[-1]][1]).days > MAX_AGE_DAYS:
            return None
        changes = []
        for e in ends[-QUARTERS:]:
            year_ago = [p for p in ends if 340 <= (e - p).days <= 390]
            if year_ago:
                changes.append((e, q[e][0] - q[year_ago[-1]][0]))
        if len(changes) < MIN_QUARTERS or changes[-1][0] != ends[-1]:
            return None
        sd = np.std([c for _, c in changes], ddof=1)
        return changes[-1][1] / sd if sd > 0 else None

    # -- SUE, estimize: releases as they arrive -----------------------------------
    def _surprise(self, r):
        est = r.wall_street_eps_estimate if self._estimate == "wallstreet" else r.consensus_eps_estimate
        if r.eps is None or est is None:
            return None
        return float(r.eps) - float(est)

    def _store(self, equity, r, surprise, price):
        if price and price > 0:
            self._sue[equity] = (r.time.date(), surprise / price)

    def _seed(self, rel, equity):
        """A company that just joined gets its latest release from history."""
        try:
            history = list(self.history[EstimizeRelease](rel, timedelta(days=MAX_AGE_DAYS + 5)))
        except Exception as e:
            self.debug(f"no Estimize history for {equity}: {e}")
            return
        for r in reversed(history):
            surprise = self._surprise(r)
            if surprise is None or r.time.date() >= self.time.date():
                continue
            prices = self.history(equity, r.time - timedelta(days=10), r.time, Resolution.DAILY,
                                  data_normalization_mode=DataNormalizationMode.RAW)
            if not prices.empty:
                self._store(equity, r, surprise, float(prices["close"].iloc[-1]))
            return

    def on_data(self, data):
        if self._signal != "estimize":
            return
        for rel, r in data.get(EstimizeRelease).items():
            equity = self._release.get(rel)
            surprise = self._surprise(r)
            if equity is None or surprise is None:
                continue
            price = self.securities[equity].price or self._snap.get(equity, (0, 0, 0))[2]
            self._store(equity, r, surprise, price)

    def _sue_now(self, s, today):
        if self._signal == "morningstar":
            return self._morningstar_sue(s, today)
        got = self._sue.get(s)
        fresh = got is not None and got[0] < today and (today - got[0]).days <= MAX_AGE_DAYS
        return got[1] if fresh else None

    # -- the month-end decision -------------------------------------------------
    def _fifth(self, df):
        picks = []
        for _, g in df.groupby("sector"):
            v = g["sue"]
            if len(g) < MIN_GROUP or v.count() == 0:
                continue
            v = v.fillna(v.median())
            if v.nunique() < 2:
                continue
            r = v.rank(pct=True)
            picks += list(r.index[r > 1 - TOP])
        return picks

    def _rebalance(self):
        if self.is_warming_up:
            return
        today = self.time.date()
        big = {s: v for s, v in self._snap.items() if v[0] >= MIN_MCAP}
        rows = [(s, sector, self._sue_now(s, today)) for s, (mcap, sector, price) in big.items()]
        df = pd.DataFrame(rows, columns=["symbol", "sector", "sue"]).set_index("symbol")
        df["sue"] = df["sue"].astype(float)
        picks = self._fifth(df) if len(df) else []

        value = self.portfolio.total_portfolio_value
        orders = [(s, -h.quantity) for s, h in self.portfolio.items() if h.invested and s not in picks]
        for s in picks:
            price = self.securities[s].price or big[s][2]
            q = int(value / len(picks) / price) - self.portfolio[s].quantity
            if q:
                orders.append((s, q))
        traded = 0.0
        for s, q in sorted(orders, key=lambda o: o[1]):      # sells first
            self.market_on_close_order(s, q)
            traded += abs(q) * (self.securities[s].price or big.get(s, (0, 0, 0))[2])

        coverage = df["sue"].notna().mean() if len(df) else 0.0
        self._decided = (today, list(big), coverage, traded / value)
        self.log(f"{today}: {len(big)} at $10B+, {coverage:.0%} with SUE, {len(picks)} picks, "
                 f"traded {traded / value:.0%} of the portfolio")

    # -- month-start bookkeeping: the month just ended, against both benchmarks --
    def _book(self):
        if self.is_warming_up:
            return
        value = self.portfolio.total_portfolio_value
        spy = self.securities[self._spy].price
        if self._last is not None:
            v0, spy0, (day0, members, coverage, turnover) = self._last
            self._rows.append({"month": (self.time - timedelta(days=5)).strftime("%Y-%m"),
                               "strategy": value / v0 - 1, "bench": self._ew_return(members, day0),
                               "spy": spy / spy0 - 1, "coverage": coverage, "turnover": turnover})
            growth = pd.DataFrame(self._rows)[["strategy", "bench", "spy"]].add(1).prod()
            self.plot("Growth of $1", "SUE fifth", growth["strategy"])
            self.plot("Growth of $1", "EW $10B+", growth["bench"])
            self.plot("Growth of $1", "SPY", growth["spy"])
        if self._decided is not None:
            self._last = (value, spy, self._decided)

    def _ew_return(self, members, day0):
        """Equal-weighted $10B+ from the decision close to the last close, no costs
        (P10's benchmark). A company gone before the month ended drops out."""
        h = self.history(members, datetime(day0.year, day0.month, day0.day), self.time, Resolution.DAILY,
                         data_normalization_mode=DataNormalizationMode.ADJUSTED)
        if h.empty:
            return float("nan")
        close = h["close"].unstack(level=0)
        return float((close.iloc[-1] / close.iloc[0] - 1).dropna().mean())

    def on_end_of_algorithm(self):
        if not self._rows:
            return
        df = pd.DataFrame(self._rows).set_index("month")
        n = len(df)
        yearly = lambda r: (1 + r).prod() ** (12 / n) - 1
        active = df["strategy"] - df["bench"]
        t = active.mean() / (active.std() / n ** 0.5)
        self.log(f"signal {self._signal}; returns {df.index[0]} .. {df.index[-1]} ({n} months), after costs")
        self.log(f"SUE fifth {yearly(df['strategy']):+.1%} a year | EW $10B+ {yearly(df['bench']):+.1%} | "
                 f"SPY {yearly(df['spy']):+.1%}")
        self.log(f"active {active.mean():+.2%} a month (plain t {t:+.1f}), ahead in {(active > 0).mean():.0%} "
                 f"of months; traded {df['turnover'].mean() * 12:.0%} of the portfolio a year (buys + sells); "
                 f"SUE coverage {df['coverage'].mean():.0%}")
        by_year = active.groupby(df.index.str[:4]).mean()
        self.log("active by year, % a month: " + "  ".join(f"{y} {v:+.2%}" for y, v in by_year.items()))
        self.set_runtime_statistic("SUE fifth / yr", f"{yearly(df['strategy']):+.1%}")
        self.set_runtime_statistic("EW $10B+ / yr", f"{yearly(df['bench']):+.1%}")
        self.set_runtime_statistic("Active / month", f"{active.mean():+.2%}")
