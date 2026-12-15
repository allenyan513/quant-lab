"""Fake data. Used by all tests.

make_store generates a data directory that matches quantlab/data/schemas.py: the real NYSE calendar, a few dozen
randomly generated companies,
then arranges the special cases listed in quantlab/testing/cases.py into it one by one. The same parameters always
produce the same data.

The numbers are all made up; they only need to look "real" enough that every code path above gets exercised: prices are
random walks with a common market factor, and statements have growth, seasonality and
a different profit margin per company. Do not use it to verify any research conclusion.

Two companies report in a currency other than USD (cases.FOREIGN always uses CAD, cases.CURRENCY_SWITCH used EUR until
the end of 2021), so there is also an
FX table fx_daily (CAD and EUR, one value per trading day).

With with_features=True it also builds the features table on this fake data with the real feature code (build_features in
quantlab/features/):
a monthly grid (the first trading day of each month from 2020) and a daily grid (the last 30 trading days), both
including the trading day after the last day of data.
(During parallel development this was a simplified placeholder; on 2026-11-20 it was changed to use the real thing
directly.)
"""
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data.portal import DataPortal
from quantlab.data.schemas import STATEMENT_ITEMS
from quantlab.data.store import Store
from quantlab.features.api import build_features

from . import cases as K

ETFS = {K.SPY: "SPY", K.RSP: "RSP", K.IWM: "IWM", K.QQQ: "QQQ"}
SECTORS = [("Technology", "Software"), ("Healthcare", "Biotechnology"), ("Financial Services", "Banks"),
           ("Industrials", "Machinery"), ("Consumer Cyclical", "Retail"), ("Energy", "Oil & Gas")]
UNIVERSE = "us_top3000_adv1m"
MIN_COMPANIES = 20


def make_store(root: Path, *, companies: int = 80, first: date = date(2019, 1, 2), last: date = date(2024, 12, 31),
               seed: int = 0, with_features: bool = True) -> Store:
    """Generate a fake data directory under root and return the opened Store."""
    if companies < MIN_COMPANIES:
        raise ValueError(f"need at least {MIN_COMPANIES} companies to fit all the special cases")
    world = _World(companies, first, last, seed)
    store = Store.init(root)
    txn = store.begin("Fake data")
    for table, frame in world.tables().items():
        txn.write(table, frame)
    txn.commit()
    store = Store(root)
    if with_features:
        portal = DataPortal(store)
        monthly, daily = world.grading_days()
        features = pd.concat([build_features(portal, [d.date() for d in monthly], "M"),
                              build_features(portal, [d.date() for d in daily], "D")], ignore_index=True)
        txn = store.begin("Fake data: features")
        txn.write("features", features)
        txn.commit()
        store = Store(root)
    return store


class _World:
    """All intermediate results of one generation. Prices, volume and market cap are "trading day x security" matrices,
    with columns in the order of self.sids."""

    def __init__(self, companies, first, last, seed):
        self.rng = np.random.default_rng(seed)
        self.seed = seed
        self.days = pd.DatetimeIndex(cal.sessions_between(first, last))
        # Trading days before the data starts are needed too: early statements' known_date falls there (they are already
        # knowable on the first day of data)
        self.all_days = pd.DatetimeIndex(cal.sessions_between(date(2016, 1, 4), last))
        self.sids = np.arange(1, 5 + companies)
        self.n, self.m = len(self.days), len(self.sids)
        self._securities()
        self._prices()
        self._statements()
        self._fx()

    # -- Helpers --

    def col(self, sid) -> int:
        return int(sid) - 1

    def on_or_after(self, d) -> pd.Timestamp:
        """The first trading day on or after d (within the data range)."""
        return self.days[min(self.days.searchsorted(pd.Timestamp(d)), self.n - 1)]

    def known_session(self, accepted_at: datetime) -> pd.Timestamp | None:
        """The first close after the receipt time: if received before 16:00 it is that day (if a trading day), otherwise
        rolled to the next trading day.
        Returns None if beyond the data range (this statement was not yet published on the last day of data)."""
        day = pd.Timestamp(accepted_at.date())
        if accepted_at.time() >= time(16, 0):
            day += pd.Timedelta(days=1)
        i = self.all_days.searchsorted(day)
        return self.all_days[i] if i < len(self.all_days) else None

    # -- Securities --

    def _securities(self):
        rng, rows = self.rng, []
        for sid in self.sids:
            sid = int(sid)
            if sid in ETFS:
                rows.append({"sid": sid, "pub": ETFS[sid], "fmp": ETFS[sid], "name": f"{ETFS[sid]} ETF",
                             "security_type": "etf", "cik": None, "share_class": None, "is_adr": False,
                             "exchange": "NYSE Arca"})
                continue
            sym = f"C{sid:03d}"
            rows.append({"sid": sid, "pub": sym, "fmp": sym, "name": f"Company {sid}", "security_type": "common",
                         "cik": f"{1000000 + sid:010d}", "share_class": None, "is_adr": False,
                         "exchange": "NASDAQ" if rng.random() < 0.5 else "NYSE"})
        s = pd.DataFrame(rows).set_index("sid")
        s.loc[K.CLASS_A, ["pub", "fmp", "share_class"]] = ["XYZ.A", "XYZ-A", "A"]
        s.loc[K.CLASS_B, ["pub", "fmp", "share_class", "cik"]] = ["XYZ.B", "XYZ-B", "B", s.at[K.CLASS_A, "cik"]]
        s.loc[K.RENAMED, ["pub", "fmp"]] = ["NEWN", "NEWN"]
        s.loc[K.ADR, "is_adr"] = True
        s.loc[K.PENNY, "cik"] = None
        s["company_id"] = [c if c else f"S{sid}" for sid, c in s["cik"].items()]
        pick = rng.integers(0, len(SECTORS), self.m)
        s["sector"] = [None if sid in ETFS else SECTORS[k][0] for sid, k in zip(s.index, pick, strict=True)]
        s["industry"] = [None if sid in ETFS else SECTORS[k][1] for sid, k in zip(s.index, pick, strict=True)]
        self.sec = s

    # -- Prices, volume, market cap --

    def _prices(self):
        rng, n, m = self.rng, self.n, self.m
        market = rng.normal(0.0004, 0.010, n)
        beta = rng.uniform(0.6, 1.4, m)
        noise = rng.normal(0, 0.016, (n, m))
        p0 = np.exp(rng.uniform(np.log(8), np.log(300), m))
        cap0 = np.exp(rng.uniform(np.log(4e8), np.log(2e11), m))
        turnover = rng.uniform(0.002, 0.008, m)
        for sid in ETFS:                                    # ETFs: track the market, very actively traded
            j = self.col(sid)
            beta[j], noise[:, j], p0[j], cap0[j], turnover[j] = 1.0, rng.normal(0, 0.001, n), 250.0 + 40 * sid, 2e11, 0.01
        ret = market[:, None] * beta[None, :] + noise
        ret[0, :] = 0.0

        j = self.col(K.PENNY)
        p0[j], cap0[j] = 0.5, 6e8
        ret[:, j] = rng.normal(0, 0.004, n)
        j = self.col(K.REVERSE_SPLIT)
        p0[j], cap0[j] = 0.6, 8e8
        ret[:, j] = rng.normal(0.0002, 0.006, n)
        p0[self.col(K.SPLIT_4_FOR_1)] = 480.0
        j = self.col(K.ILLIQUID)
        cap0[j], turnover[j] = 3e10, 1e-5                   # about $300k traded per day
        cap0[self.col(K.CLASS_A)], cap0[self.col(K.CLASS_B)] = 2e10, 2e10
        turnover[self.col(K.CLASS_A)], turnover[self.col(K.CLASS_B)] = 0.001, 0.006

        close = p0[None, :] * np.cumprod(1 + ret, axis=0)   # first treat it as a continuous price with no splits
        for sid in (K.PENNY, K.REVERSE_SPLIT):              # these two always stay under $1
            close[:, self.col(sid)] = np.clip(close[:, self.col(sid)], 0.2, 0.95)
        shares = np.tile(cap0 / p0, (n, 1))

        self.split_rows = []
        for sid, when, ratio in ((K.SPLIT_4_FOR_1, K.SPLIT_DATE, 4.0), (K.REVERSE_SPLIT, K.REVERSE_SPLIT_DATE, 0.1)):
            j, day = self.col(sid), self.on_or_after(when)
            after = self.days >= day
            close[after, j] /= ratio                        # the raw price jumps on the split day
            shares[after, j] *= ratio
            self.split_rows.append({"sid": sid, "date": day, "ratio": ratio, "known_date": day})

        volume = shares * turnover[None, :] * np.exp(rng.normal(0, 0.5, (n, m)))
        open_ = np.vstack([close[:1], close[:-1]]) * (1 + rng.normal(0, 0.003, (n, m)))
        # the open on the split day should also be at the new price level
        open_[0] = close[0]
        for row in self.split_rows:
            j, i = self.col(row["sid"]), self.days.get_loc(row["date"])
            open_[i, j] = close[i, j] * (1 + rng.normal(0, 0.003))
        high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.004, (n, m))))
        low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.004, (n, m))))

        alive = np.ones((n, m), dtype=bool)                 # whether this security trades on this day
        alive[self.days > pd.Timestamp(K.DELIST_DATE), self.col(K.DELISTED)] = False
        alive[self.days < pd.Timestamp(K.IPO_DATE), self.col(K.IPO)] = False
        self.close, self.open, self.high, self.low = close, open_, high, low
        self.volume, self.shares, self.alive = volume, shares, alive
        self.cap = close * shares

        self.dividend_rows = []
        for sid, rate in ((K.SPY, 0.004), (K.QQQ, 0.002), (K.DIVIDEND_PAYER, 0.006)):
            j = self.col(sid)
            for year in range(self.days[0].year, self.days[-1].year + 1):
                for month in (3, 6, 9, 12):
                    i = self.days.searchsorted(pd.Timestamp(year, month, 15))
                    if 0 < i < n:
                        self.dividend_rows.append({"sid": sid, "ex_date": self.days[i], "known_date": self.days[i],
                                                   "amount": round(float(close[i - 1, j]) * rate, 4)})

    # -- Statements --

    def _statements(self):
        rng, rows = self.rng, []
        ends = pd.date_range("2016-12-31", self.days[-1], freq="QE")
        for sid in self.sids:
            sid = int(sid)
            if sid in ETFS or sid == K.NO_STATEMENTS:
                continue
            j = self.col(sid)
            cap0 = float(self.cap[0, j])
            rev0 = cap0 / rng.uniform(6, 30)                # quarterly revenue
            growth = rng.uniform(-0.01, 0.04)
            gm, om = rng.uniform(0.3, 0.7), rng.uniform(0.04, 0.3)
            ka, kd, ke = rng.uniform(0.8, 2.5), rng.uniform(0.0, 0.4), rng.uniform(0.2, 0.6)
            if sid == K.NEGATIVE_CAPITAL:
                kd, ke = 0.1, -0.3
            season = rng.uniform(0.9, 1.1, 4)
            for t, end in enumerate(ends):
                if sid == K.IPO and end < pd.Timestamp("2022-09-30"):
                    continue
                rev = rev0 * (1 + growth) ** t * season[t % 4] * rng.uniform(0.96, 1.04)
                gross = rev * gm
                op = rev * om * rng.uniform(0.8, 1.2)
                rd = rev * 0.05
                interest = rev * 0.01 * kd
                pretax = op - interest
                tax = pretax * 0.21
                ni = pretax - tax
                dep, sbc = rev * 0.03, rev * 0.02
                assets = 4 * rev * ka
                debt, equity = assets * kd, assets * ke
                shares = float(self.shares[min(self.days.searchsorted(end), self.n - 1), j])
                cfo = ni + dep + sbc
                capex = -rev * 0.06
                accepted = datetime.combine(end.date() + timedelta(days=int(rng.integers(25, 46))),
                                            time(16, 30) if rng.random() < 0.7 else time(8, 5))
                imputed = False
                if sid == K.LATE_FILER and end.date() == K.LATE_PERIOD:
                    accepted = datetime(2023, 4, 5, 16, 30)
                if sid == K.PLACEHOLDER and end.date() == K.PLACEHOLDER_PERIOD:
                    accepted, imputed = datetime.combine(end.date() + timedelta(days=45), time(0, 0)), True
                rows.append({
                    "sid": sid, "freq": "Q", "period_end": end, "version": 1, "fiscal_year": end.year,
                    "fiscal_period": f"Q{end.quarter}", "currency": "USD", "accepted_at": accepted,
                    "known_date": self.known_session(accepted), "known_imputed": imputed,
                    "revenue": rev, "cost_of_revenue": rev - gross, "gross_profit": gross, "operating_income": op,
                    "pretax_income": pretax, "income_tax": tax, "net_income": ni, "ebitda": op + dep,
                    "interest_expense": interest, "rd_expense": rd, "sga_expense": gross - op - rd,
                    "eps_diluted": ni / shares, "shares_diluted": shares,
                    "total_assets": assets, "total_current_assets": assets * 0.4, "cash_and_equivalents": assets * 0.1,
                    "receivables": assets * 0.1, "inventory": assets * 0.08, "goodwill_intangibles": assets * 0.15,
                    "total_liabilities": assets - equity, "total_current_liabilities": assets * 0.25,
                    "short_term_debt": debt * 0.2, "long_term_debt": debt * 0.8, "total_debt": debt,
                    "total_equity": equity, "minority_interest": 0.0, "retained_earnings": equity * 0.5,
                    "cfo": cfo, "capex": capex, "fcf": cfo + capex, "depreciation": dep, "stock_comp": sbc,
                    "dividends_paid": -0.3 * ni if sid == K.DIVIDEND_PAYER else 0.0, "buybacks": -0.1 * ni,
                })
        q = pd.DataFrame(rows)
        # drop those not yet published on the last day of data
        q = q[q["known_date"].notna()].reset_index(drop=True)
        q.loc[q["sid"] == K.FOREIGN, "currency"] = "CAD"           # amounts are generated as usual, treated as CAD
        q.loc[(q["sid"] == K.CURRENCY_SWITCH) & (q["period_end"] < pd.Timestamp(K.SWITCH_PERIOD)), "currency"] = "EUR"

        flows = ["revenue", "cost_of_revenue", "gross_profit", "operating_income", "pretax_income", "income_tax",
                 "net_income", "ebitda", "interest_expense", "rd_expense", "sga_expense", "eps_diluted",
                 "cfo", "capex", "fcf", "depreciation", "stock_comp", "dividends_paid", "buybacks"]
        stocks = [c for c in STATEMENT_ITEMS if c not in flows]
        annual = []
        for (_sid, _year), g in q.groupby(["sid", "fiscal_year"]):
            # an annual report exists only when all four quarters are there
            if len(g) == 4:
                last = g.sort_values("period_end").iloc[-1]
                annual.append({**last[["sid", "period_end", "version", "fiscal_year", "currency", "accepted_at",
                                       "known_date", "known_imputed"]].to_dict(),
                               "freq": "A", "fiscal_period": "FY", **g[flows].sum().to_dict(),
                               **last[stocks].to_dict()})

        restated = q[(q["sid"] == K.RESTATED) & (q["period_end"] == pd.Timestamp(K.RESTATED_PERIOD))].copy()
        restated["version"] = 2
        restated["net_income"] *= 0.8
        restated["eps_diluted"] *= 0.8
        restated["known_date"] = self.on_or_after(K.RESTATED_KNOWN)
        self.statements = pd.concat([q, pd.DataFrame(annual), restated], ignore_index=True)

    # -- FX --

    def _fx(self):
        """K.FX_CURRENCIES one rate per trading day (what 1 unit is worth in USD): a random walk with a little
        volatility.
        Uses its own random numbers and leaves the self.rng sequence alone: none of the data before FX was added
        changes."""
        rng = np.random.default_rng(self.seed + 7919)
        start, vol = {"CAD": 0.76, "EUR": 1.15}, {"CAD": 0.004, "EUR": 0.005}
        self.fx = {}
        for cur in K.FX_CURRENCIES:
            steps = rng.normal(0, vol[cur], self.n)
            steps[0] = 0.0
            self.fx[cur] = np.round(start[cur] * np.exp(np.cumsum(steps)), 6)

    # -- All core tables --

    def tables(self) -> dict[str, pd.DataFrame]:
        rng, days, sec = self.rng, self.days, self.sec
        rows, cols = np.nonzero(self.alive)
        prices = pd.DataFrame({"sid": self.sids[cols], "date": days[rows], "open": self.open[rows, cols],
                               "high": self.high[rows, cols], "low": self.low[rows, cols],
                               "close": self.close[rows, cols], "volume": np.round(self.volume[rows, cols]),
                               "known_date": days[rows]})
        caps = pd.DataFrame({"sid": self.sids[cols], "date": days[rows], "market_cap": self.cap[rows, cols],
                             "shares": self.shares[rows, cols], "known_date": days[rows]})
        first = {int(s): days[self.alive[:, self.col(s)].argmax()] for s in self.sids}
        delist_day = self.on_or_after(K.DELIST_DATE)
        if delist_day > pd.Timestamp(K.DELIST_DATE):
            delist_day = days[days.searchsorted(pd.Timestamp(K.DELIST_DATE)) - 1]

        securities = pd.DataFrame({
            "sid": sec.index, "company_id": sec["company_id"], "name": sec["name"], "exchange": sec["exchange"],
            "security_type": sec["security_type"], "is_adr": sec["is_adr"], "share_class": sec["share_class"],
            "cik": sec["cik"], "first_date": [first[s] for s in sec.index],
            "last_date": [delist_day if s == K.DELISTED else None for s in sec.index],
            "known_date": [first[s] for s in sec.index]})

        symbols = []
        rename_day = self.on_or_after(K.RENAME_DATE)
        for sid, r in sec.iterrows():
            if sid == K.RENAMED:
                before = days[days.get_loc(rename_day) - 1]
                symbols.append({"sid": sid, "start_date": first[sid], "end_date": before, "symbol_fmp": K.OLD_SYMBOL,
                                "symbol_pub": K.OLD_SYMBOL, "known_date": first[sid]})
                symbols.append({"sid": sid, "start_date": rename_day, "end_date": None, "symbol_fmp": r["fmp"],
                                "symbol_pub": r["pub"], "known_date": rename_day})
            else:
                symbols.append({"sid": sid, "start_date": first[sid], "end_date": None, "symbol_fmp": r["fmp"],
                                "symbol_pub": r["pub"], "known_date": first[sid]})

        sectors = pd.DataFrame({"sid": sec.index, "date": [first[s] for s in sec.index], "sector": sec["sector"],
                                "industry": sec["industry"], "known_date": [first[s] for s in sec.index]})
        sectors = sectors[sectors["sector"].notna()]

        q = self.statements[(self.statements["freq"] == "Q") & (self.statements["version"] == 1)]
        announce = pd.to_datetime(q["accepted_at"]).dt.normalize()
        every = self.all_days
        # the 2nd trading day after the announcement
        idx = np.minimum(every.searchsorted(announce) + 2, len(every))
        earnings = pd.DataFrame({
            "sid": q["sid"].to_numpy(), "announce_date": announce.to_numpy(), "period_end": q["period_end"].to_numpy(),
            "when": np.where(pd.to_datetime(q["accepted_at"]).dt.hour >= 16, "amc", "bmo"),
            "eps_actual": q["eps_diluted"].to_numpy(),
            "eps_estimate": q["eps_diluted"].to_numpy() * rng.uniform(0.9, 1.1, len(q)),
            "revenue_actual": q["revenue"].to_numpy(),
            "revenue_estimate": q["revenue"].to_numpy() * rng.uniform(0.97, 1.03, len(q)),
            "known_idx": idx})
        earnings = earnings[earnings["known_idx"] < len(every)]
        earnings["known_date"] = every[earnings.pop("known_idx").to_numpy()]
        earnings = earnings.drop_duplicates(["sid", "announce_date"])

        # one estimate snapshot 30 days before the end of each period
        snap = pd.to_datetime(q["period_end"]) - pd.Timedelta(days=30)
        ok = (snap >= days[0]).to_numpy()
        snap_days = days[np.minimum(days.searchsorted(snap[ok]), self.n - 1)]
        estimates = pd.DataFrame({
            "sid": q["sid"].to_numpy()[ok], "date": snap_days, "freq": "Q", "period_end": q["period_end"].to_numpy()[ok],
            "eps_avg": q["eps_diluted"].to_numpy()[ok] * rng.uniform(0.9, 1.1, ok.sum()),
            "eps_high": q["eps_diluted"].to_numpy()[ok] * 1.2, "eps_low": q["eps_diluted"].to_numpy()[ok] * 0.8,
            "revenue_avg": q["revenue"].to_numpy()[ok] * rng.uniform(0.97, 1.03, ok.sum()),
            "n_analysts": rng.integers(3, 25, ok.sum()), "known_date": snap_days})

        companies = [int(s) for s in self.sids if s not in ETFS]
        picks = rng.choice(companies, 40)
        rating_days = days[rng.integers(0, self.n, 40)]
        ratings = pd.DataFrame({"sid": picks, "date": rating_days, "firm": [f"Firm {k % 7}" for k in range(40)],
                                "action": rng.choice(["upgrade", "downgrade", "maintain"], 40),
                                "from_grade": rng.choice(["Buy", "Hold", "Sell"], 40),
                                "to_grade": rng.choice(["Buy", "Hold", "Sell"], 40), "known_date": rating_days})
        ratings = ratings[[self.alive[days.get_loc(d), self.col(s)] for s, d in zip(ratings["sid"], ratings["date"], strict=True)]]
        ratings = ratings.drop_duplicates(["sid", "date", "firm"])

        return {
            "calendar": pd.DataFrame({"date": days, "is_half_day": [cal.is_half_day(d.date()) for d in days]}),
            "securities": securities, "symbols": pd.DataFrame(symbols), "sectors": sectors,
            "prices_daily": prices, "splits": pd.DataFrame(self.split_rows),
            "dividends": pd.DataFrame(self.dividend_rows),
            "delistings": pd.DataFrame([{"sid": K.DELISTED, "last_date": delist_day, "kind": "acquired",
                                         "known_date": delist_day}]),
            "market_cap": caps, "statements": self.statements, "earnings": earnings, "estimates": estimates,
            "ratings": ratings,
            "fx_daily": pd.DataFrame({"currency": np.repeat(list(self.fx), self.n), "date": np.tile(days, len(self.fx)),
                                      "usd_per_unit": np.concatenate(list(self.fx.values())),
                                      "known_date": np.tile(days, len(self.fx))}),
            "ff_factors": self._ff(days),
        }

    def _ff(self, days: pd.DatetimeIndex) -> pd.DataFrame:
        """Fama-French factors: monthly (month end of each full month) and daily (each trading day), random small
        numbers, only version 1,
        knowable on the last day of data. Uses its own random numbers and leaves the other tables alone."""
        rng = np.random.default_rng(self.seed + 1)
        month_ends = pd.date_range(days[0], days[-1], freq="ME")
        frames = []
        for freq, when, scale in (("M", month_ends, 0.03), ("D", days, 0.006)):
            v = rng.normal(0, scale, (len(when), 6))
            frames.append(pd.DataFrame({"freq": freq, "date": when, "version": 1,
                                        **dict(zip(["mkt_rf", "smb", "hml", "rmw", "cma", "mom"], v.T, strict=True)),
                                        "rf": 0.03 / (12 if freq == "M" else 252), "known_date": days[-1]}))
        return pd.concat(frames, ignore_index=True)

    # -- Rating days of the features table --

    def grading_days(self) -> tuple[list[pd.Timestamp], list[pd.Timestamp]]:
        """(monthly grid, daily grid). Monthly: the first trading day of each month from 2020. Daily: the last 30
        trading days.
        Both grids include the trading day after the last day of data, so that "rate for tomorrow" has features to
        read."""
        month_first = pd.Series(self.days, index=self.days).groupby([self.days.year, self.days.month]).first()
        monthly = [d for d in month_first if d >= pd.Timestamp("2020-01-01")]
        tomorrow = pd.Timestamp(cal.next_session(self.days[-1].date()))
        daily = list(self.days[-30:]) + [tomorrow]
        if tomorrow.month != self.days[-1].month:
            monthly.append(tomorrow)
        return monthly, daily


# -- Fake backtest directories (a fake trained model is in quantlab/testing/trained.py) --


def fake_insights(store: Store, as_of: date, feature: str = "roic", grid: str = "D", version: str = "t1",
                  rows_of_day: pd.DataFrame | None = None) -> dict:
    """Build one day's insight file with the fake features table (the format of insights/<date>.json written by the
    engine): score by one feature,
    those with a score are long (magnitude = score), those without are flat. Raises KeyError if features does not have
    this day. rows_of_day: that day's rows of the features table, already read (make_runs reads them all at once)."""
    x = rows_of_day if rows_of_day is not None else \
        store.read("features", where="date = ? and grid = ? and in_universe", params=[as_of, grid])
    if x.empty:
        raise KeyError(f"the fake features table has no {as_of} (grid={grid})")
    rows = []
    for sid, symbol, v in zip(x["sid"], x["symbol"], x[feature], strict=True):
        up = pd.notna(v)
        rows.append({"symbol": symbol, "sid": int(sid), "direction": "up" if up else "flat", "period_days": 365.0,
                     "magnitude": float(v) if up else None, "confidence": None, "weight": None,
                     "tag": None if up else "missing_data", "source_model": version})
    return {"as_of": as_of.isoformat(), "data_through": pd.Timestamp(x["known_date"].iloc[0]).date().isoformat(),
            "insights": rows}


def make_runs(store: Store, n: int = 3) -> list[str]:
    """Build a few backtest directories (<root>/runs/<run_id>/), returning their run_ids.
    The first n-1 are finished, the last one failed. Insights come from fake_insights, and the numbers of the evaluation
    results are made up."""
    days = store.sql("select distinct date from features where grid = 'M' order by date")["date"]
    by_day = dict(iter(store.read("features", where="grid = 'M' and in_universe").groupby("date")))   # one read, not one per day
    rng = np.random.default_rng(1)
    out = []
    for k in range(n):
        run_id = f"2025010{k + 1}T120000-{k:06x}"
        failed = n > 1 and k == n - 1
        run_dir = store.root / "runs" / run_id
        (run_dir / "insights").mkdir(parents=True, exist_ok=True)
        (run_dir / "charts").mkdir(exist_ok=True)
        feature = ["roic", "earnings_yield", "profit_stability"][k % 3]
        used = days if not failed else days[:5]
        monthly = []
        for d in used:
            body = fake_insights(store, d.date(), feature=feature, grid="M", version=f"t{k + 1}", rows_of_day=by_day.get(d))
            (run_dir / "insights" / f"{d.date()}.json").write_text(json.dumps(body, ensure_ascii=False))
            scored = sum(i["direction"] == "up" for i in body["insights"])
            base = float(rng.uniform(38, 50))
            hit = {g: base + float(rng.normal(3 - 1.5 * i, 2.0)) for i, g in enumerate("SABCD")}
            monthly.append({"date": str(d.date()), "base": round(base, 2), **{g: round(v, 2) for g, v in hit.items()},
                            "main": round(hit["S"] - base, 2), "s_d": round(hit["S"] - hit["D"], 2),
                            "n": scored, "changed": round(float(rng.uniform(5, 15)), 1)})
        m = pd.DataFrame(monthly)
        run = {"run_id": run_id, "kind": "backtest", "name": "long_12m", "params": {"version": f"t{k + 1}"},
               "start": str(used.iloc[0].date()), "end": str(used.iloc[-1].date()), "code_version": "fixture",
               "data_version": store.version, "where": "local", "status": "failed" if failed else "completed",
               "started_at": f"2025-01-0{k + 1}T12:00:00Z", "finished_at": f"2025-01-0{k + 1}T12:03:20Z",
               "statistics": {"Insight Days": str(len(used)), "Elapsed": "200 s"},
               "error": "RuntimeError('Fake data: this backtest fails on purpose')" if failed else None}
        (run_dir / "run.json").write_text(json.dumps(run, ensure_ascii=False, indent=1))
        (run_dir / "log.txt").write_text("".join(f"{d.date()} 09:00:00 [LOG] insights {d.date()}\n" for d in used)
                                         + ("2020-05-01 09:00:00 [ERROR] Fake data: this backtest fails on purpose\n" if failed else ""))
        (run_dir / "charts" / "Insight Count.json").write_text(json.dumps(
            {"series": {"Scored": [[r["date"], r["n"]] for r in monthly]}}, ensure_ascii=False))
        if not failed:
            years = pd.to_datetime(m["date"]).dt.year
            main, t = float(m["main"].mean()), float(m["main"].mean() / (m["main"].std(ddof=1) / np.sqrt(len(m))))
            early, late = m.loc[years <= 2020, "main"].mean(), m.loc[years >= 2021, "main"].mean()
            checks = {"main>0,t>=2": bool(main > 0 and t >= 2), "两段都>0": bool(early > 0 and late > 0),
                      "ex_s_t>-2": True, "changed<25": bool(m["changed"].mean() < 25)}
            evaluation = {"horizon": 12, "grid": "M", "summary": {
                "main": round(main, 2), "main_t": round(t, 2), "main_2008_2020": round(float(early), 2),
                "main_2021": round(float(late), 2), "s_d": round(float(m["s_d"].mean()), 2), "s_d_t": round(t * 1.1, 2),
                "ex_s_t": 1.2, "changed": round(float(m["changed"].mean()), 1), "coverage": 85.0,
                "passed": all(checks.values()), "checks": checks},
                "monthly": monthly,
                "yearly": [{"year": int(y), "main": round(float(g["main"].mean()), 2), "s_d": round(float(g["s_d"].mean()), 2)}
                           for y, g in m.groupby(years)]}
            (run_dir / "evaluation.json").write_text(json.dumps(evaluation, ensure_ascii=False))
        out.append(run_id)
    return out


class FakeYahoo:
    """A second-opinion source for tests (quantlab/data/second_opinion.Source). Knows only the symbols given; the
    default knows none, so every item stays for a person, as before the second opinion."""

    def __init__(self, shares=None, splits=None, closes=None, history=None):
        self._shares = shares or {}           # symbol -> shares now
        self._splits = splits or {}           # symbol -> {date: ratio}
        self._closes = closes or {}           # symbol -> {date: close adjusted for later splits}
        self._history = history or {}         # symbol -> {date: shares as reported then}
        self.asked: list[str] = []

    def shares(self, symbol):
        self.asked.append(symbol)
        return self._shares.get(symbol)

    def splits(self, symbol):
        if symbol not in self._shares:
            return None
        s = self._splits.get(symbol, {})
        return pd.Series(list(s.values()), index=pd.to_datetime(list(s.keys())), dtype=float)

    def closes(self, symbol, first, last):
        c = self._closes.get(symbol)
        if not c:
            return None
        s = pd.Series(c, dtype=float)
        s.index = pd.to_datetime(s.index)
        return s[(s.index >= pd.Timestamp(first)) & (s.index <= pd.Timestamp(last))]

    def share_history(self, symbol):
        h = self._history.get(symbol)
        if not h:
            return None
        return pd.Series(list(h.values()), index=pd.to_datetime(list(h.keys())), dtype=float).sort_index()
