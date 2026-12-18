"""A fake FMP: takes the fake data (quantlab/testing/fixtures.py) as the "world" and serves it using FMP's endpoints and field names.

Usage: fake = FakeFmp(world, today); source = fake.provider() (the real FMP provider over the fake client). world is the data directory made by make_store, today is "today":
the fake FMP can only give data up to and including today, like the real FMP. Moving today forward means a few days have passed.

It imitates these quirks of the real FMP:
- The historical price fields are called adjOpen / adjClose, but hold raw prices.
- Statements give only the current version (after a restatement the new numbers are served, the received time unchanged); the placeholder received time equals the period end.
- After a ticker change the old ticker cannot be looked up, and the history hangs under the new ticker.
- Batch endpoints return 402.
"""
import gzip
import json
from collections import Counter
from datetime import date
from pathlib import Path

import httpx
import pandas as pd

from quantlab.data.providers.fmp.client import FmpClient
from quantlab.data.providers.fmp.parse import FIELD_MAP
from quantlab.data.providers.fmp.provider import FmpProvider

EXCHANGE_SHORT = {"NASDAQ": "NASDAQ", "NYSE": "NYSE", "NYSE Arca": "AMEX"}


class FakeFmp:
    def __init__(self, world, today: date):
        self.today = today
        self.calls: list[tuple[str, dict]] = []
        self.served: list[tuple[str, dict]] = []     # the calls answered with 200: the ones the client archives
        self.fail_symbols: set[str] = set()         # the history price endpoint returns 500 for these tickers
        self.fail_after: int | None = None          # after the Nth call everything returns 500 (simulates a cut-off midway)
        self.hide_from_screener: set[str] = set()   # the screener misses these tickers (like the real FMP missing GOOGL)
        self.spoil: dict = {}                       # endpoint -> f(query, response) -> response: bad data on purpose
        r = world.read
        self.sec = r("securities").set_index("sid")
        self.sym = r("symbols")
        self.px = r("prices_daily")
        self.cap = r("market_cap")
        self.splits, self.dividends = r("splits"), r("dividends")
        self.st = r("statements")
        self.earn = r("earnings")
        self.ratings, self.estimates = r("ratings"), r("estimates")
        self.sectors, self.delisted = r("sectors"), r("delistings")
        self.fx = r("fx_daily")
        self.treasury = r("treasury_daily")

    def client(self, **kw) -> FmpClient:
        return FmpClient("fake-key", rate=10 ** 9, transport=httpx.MockTransport(self._handle), sleep=lambda s: None, **kw)

    def provider(self, **kw) -> FmpProvider:
        return FmpProvider(self.client(**kw))

    # -- The world as of today --

    def _ts(self):
        return pd.Timestamp(self.today)

    def _listed(self) -> pd.DataFrame:
        """Securities trading on today, and their tickers at that time."""
        t = self._ts()
        y = self.sym[(self.sym["start_date"] <= t) & (self.sym["end_date"].isna() | (self.sym["end_date"] >= t))]
        s = self.sec[(self.sec["first_date"] <= t) & (self.sec["last_date"].isna() | (self.sec["last_date"] >= t))]
        return s.join(y.set_index("sid")[["symbol_fmp"]], how="inner")

    def _sid(self, symbol: str):
        """FMP only knows current tickers. A delisted security can still be looked up by its last ticker."""
        t = self._ts()
        y = self.sym[(self.sym["symbol_fmp"] == symbol) & (self.sym["start_date"] <= t)
                     & (self.sym["end_date"].isna() | (self.sym["end_date"] >= t))]
        return int(y["sid"].iloc[0]) if len(y) else None

    # -- Endpoints --

    def _handle(self, request: httpx.Request) -> httpx.Response:
        endpoint = request.url.path.removeprefix("/stable/")
        q = dict(request.url.params)
        q.pop("apikey", None)
        self.calls.append((endpoint, q))
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            return httpx.Response(500)
        handler = getattr(self, "_" + endpoint.replace("-", "_").replace("/", "__"), None)
        if endpoint.endswith("-bulk") or handler is None:
            return httpx.Response(402, text="Restricted Endpoint")
        out = handler(q)
        if endpoint in self.spoil:
            out = self.spoil[endpoint](q, out)
        out = out if isinstance(out, httpx.Response) else httpx.Response(200, content=json.dumps(out, default=str))
        if out.status_code == 200:
            self.served.append((endpoint, q))
        return out

    def unarchived(self, root: Path) -> list[tuple[str, dict]]:
        """The calls answered with 200 that no raw file under root/raw/fmp holds (each archived line counts once)."""
        key = lambda e, q: (e, tuple(sorted((k, str(v)) for k, v in q.items())))      # noqa: E731
        have = Counter()
        for f in (Path(root) / "raw" / "fmp").rglob("*.jsonl.gz"):
            endpoint = f.parent.relative_to(Path(root) / "raw" / "fmp").as_posix()
            with gzip.open(f, "rt") as lines:
                have.update(key(endpoint, json.loads(line)["params"]) for line in lines)
        missing = []
        for e, q in self.served:
            if have[key(e, q)]:
                have[key(e, q)] -= 1
            else:
                missing.append((e, q))
        return missing

    def _company_screener(self, q):
        s = self._listed()
        s = s[(s["security_type"] != "etf") & ~s["symbol_fmp"].isin(self.hide_from_screener)]
        s = s[s["exchange"].map(EXCHANGE_SHORT) == q["exchange"]]
        return [{"symbol": r.symbol_fmp, "companyName": r.name, "exchangeShortName": q["exchange"], "isEtf": False,
                 "isFund": False, "isActivelyTrading": True} for r in s.itertuples()]

    def _profile(self, q):
        sid = self._sid(q["symbol"])
        if sid is None:
            return []
        r = self.sec.loc[sid]
        sector = self.sectors[self.sectors["sid"] == sid].sort_values("date").tail(1)
        return [{"symbol": q["symbol"], "companyName": r["name"], "exchange": EXCHANGE_SHORT[r["exchange"]],
                 "cik": r["cik"], "isAdr": bool(r["is_adr"]), "isEtf": r["security_type"] == "etf", "isFund": False,
                 "ipoDate": str(r["first_date"].date()),
                 "sector": sector["sector"].iloc[0] if len(sector) else None,
                 "industry": sector["industry"].iloc[0] if len(sector) else None}]

    def _symbol_change(self, q):
        y = self.sym.sort_values(["sid", "start_date"])
        prev = y.groupby("sid")["symbol_fmp"].shift()
        y = y[prev.notna() & (y["start_date"] <= self._ts())]
        return [{"date": str(d.date()), "companyName": "", "oldSymbol": o, "newSymbol": n}
                for d, o, n in zip(y["start_date"], prev[y.index], y["symbol_fmp"], strict=True)]

    def _historical_price_eod__non_split_adjusted(self, q):
        if q["symbol"] in self.fail_symbols:
            return httpx.Response(500)
        sid = self._sid(q["symbol"])
        p = self.px[(self.px["sid"] == sid) & (self.px["date"] >= q["from"])
                    & (self.px["date"] <= min(pd.Timestamp(q["to"]), self._ts()))].sort_values("date", ascending=False)
        return [{"symbol": q["symbol"], "date": str(d.date()), "adjOpen": o, "adjHigh": h, "adjLow": lo, "adjClose": c,
                 "volume": v} for d, o, h, lo, c, v in zip(p["date"], p["open"], p["high"], p["low"], p["close"],
                                                            p["volume"], strict=True)]

    def _historical_price_eod__light(self, q):
        """FX daily bars: only USDxxx (how much xxx per 1 USD). The real FMP's FX has weekend rows too, so here a Saturday row is added after every Friday."""
        sym = q["symbol"]
        if not sym.startswith("USD") or len(sym) != 6:
            return []
        f = self.fx[(self.fx["currency"] == sym[3:]) & (self.fx["date"] >= q["from"])
                    & (self.fx["date"] <= min(pd.Timestamp(q["to"]), self._ts()))].sort_values("date", ascending=False)
        out = []
        for d, v in zip(f["date"], f["usd_per_unit"], strict=True):
            if d.weekday() == 4 and d + pd.Timedelta(days=1) <= min(pd.Timestamp(q["to"]), self._ts()):
                out.append({"symbol": sym, "date": str((d + pd.Timedelta(days=1)).date()), "price": 1 / v * 1.5, "volume": 1})
            out.append({"symbol": sym, "date": str(d.date()), "price": 1 / v, "volume": 1000})
        return out

    def _treasury_rates(self, q):
        """Treasury yields in percent, newest first, like FMP; more than 90 days asked for is refused (FMP's limit)."""
        lo, hi = pd.Timestamp(q["from"]), min(pd.Timestamp(q["to"]), self._ts())
        if (pd.Timestamp(q["to"]) - lo).days > 90:
            return httpx.Response(400, text="date range is limited to 90 days")
        t = self.treasury[(self.treasury["date"] >= lo) & (self.treasury["date"] <= hi)].sort_values("date", ascending=False)
        cols = [c for c in t.columns if c not in ("date", "known_date")]
        return [{"date": str(d.date()), **{c: round(float(v) * 100, 4) for c, v in zip(cols, row, strict=True)}}
                for d, row in zip(t["date"], t[cols].to_numpy(), strict=True)]

    def _historical_market_capitalization(self, q):
        sid = self._sid(q["symbol"])
        c = self.cap[(self.cap["sid"] == sid) & (self.cap["date"] >= q["from"])
                     & (self.cap["date"] <= min(pd.Timestamp(q["to"]), self._ts()))]
        return [{"symbol": q["symbol"], "date": str(d.date()), "marketCap": m}
                for d, m in zip(c["date"], c["market_cap"], strict=True)]

    def _market_capitalization_batch(self, q):
        out = []
        for symbol in q["symbols"].split(","):
            sid = self._sid(symbol)
            c = self.cap[(self.cap["sid"] == sid) & (self.cap["date"] == self._ts())]
            if len(c):
                out.append({"symbol": symbol, "date": str(self.today), "marketCap": float(c["market_cap"].iloc[0])})
        return out

    def _batch_quote(self, q):
        """The live quote: each code's last market cap up to today."""
        c = self.cap[self.cap["date"] <= self._ts()].sort_values("date").drop_duplicates("sid", keep="last")
        cap = dict(zip(c["sid"], c["market_cap"], strict=True))
        return [{"symbol": s, "price": None, "marketCap": float(cap[sid])}
                for s in q["symbols"].split(",") if (sid := self._sid(s)) is not None and sid in cap]

    def _splits(self, q):
        s = self.splits[(self.splits["sid"] == self._sid(q["symbol"])) & (self.splits["date"] <= self._ts())]
        return [self._split(q["symbol"], r) for r in s.itertuples()]

    def _dividends(self, q):
        d = self.dividends[(self.dividends["sid"] == self._sid(q["symbol"])) & (self.dividends["ex_date"] <= self._ts())]
        return [self._dividend(q["symbol"], r) for r in d.itertuples()]

    def _splits_calendar(self, q):
        s = self.splits[(self.splits["date"] >= q["from"]) & (self.splits["date"] <= min(pd.Timestamp(q["to"]), self._ts()))]
        symbol = self._listed()["symbol_fmp"]
        return [self._split(symbol[r.sid], r) for r in s.itertuples() if r.sid in symbol.index]

    def _dividends_calendar(self, q):
        d = self.dividends[(self.dividends["ex_date"] >= q["from"])
                           & (self.dividends["ex_date"] <= min(pd.Timestamp(q["to"]), self._ts()))]
        symbol = self._listed()["symbol_fmp"]
        return [self._dividend(symbol[r.sid], r) for r in d.itertuples() if r.sid in symbol.index]

    @staticmethod
    def _split(symbol, r):
        num, den = (r.ratio, 1) if r.ratio >= 1 else (1, round(1 / r.ratio))
        return {"symbol": symbol, "date": str(r.date.date()), "numerator": num, "denominator": den, "splitType": "stock-split"}

    @staticmethod
    def _dividend(symbol, r):
        return {"symbol": symbol, "date": str(r.ex_date.date()), "dividend": r.amount, "adjDividend": r.amount / 2}

    def _statement(self, q, kind):
        sid = self._sid(q["symbol"])
        freq = "Q" if q["period"] == "quarter" else "A"
        s = self.st[(self.st["sid"] == sid) & (self.st["freq"] == freq) & (self.st["known_date"] <= self._ts())]
        first_known = s.sort_values("version").drop_duplicates("period_end")          # the received time is the first version's
        s = s.sort_values("version").drop_duplicates("period_end", keep="last")       # the numbers are the current version's
        s = s.sort_values("period_end", ascending=False).head(int(q["limit"]))
        accepted = first_known.set_index("period_end")
        out = []
        for r in s.to_dict("records"):
            first = accepted.loc[r["period_end"]]
            when = r["period_end"] if first["known_imputed"] else first["accepted_at"]      # placeholder value: equal to the period end
            row = {"date": str(r["period_end"].date()), "symbol": q["symbol"], "reportedCurrency": r["currency"],
                   "cik": "", "filingDate": str(pd.Timestamp(when).date()),
                   "acceptedDate": pd.Timestamp(when).strftime("%Y-%m-%d %H:%M:%S"),
                   "fiscalYear": str(r["fiscal_year"]), "period": r["fiscal_period"]}
            row.update({field: r[col] for col, (k, field) in FIELD_MAP.items() if k == kind})
            out.append(row)
        return out

    def _income_statement(self, q):
        return self._statement(q, "income")

    def _balance_sheet_statement(self, q):
        return self._statement(q, "balance")

    def _cash_flow_statement(self, q):
        return self._statement(q, "cashflow")

    def _earnings_calendar(self, q):
        e = self.earn[(self.earn["announce_date"] >= q["from"])
                      & (self.earn["announce_date"] <= min(pd.Timestamp(q["to"]), self._ts()))]
        symbol = self._listed()["symbol_fmp"]
        return [self._earning(symbol[r.sid], r) for r in e.itertuples() if r.sid in symbol.index]

    def _earnings(self, q):
        e = self.earn[(self.earn["sid"] == self._sid(q["symbol"])) & (self.earn["announce_date"] <= self._ts())]
        e = e.sort_values("announce_date", ascending=False).head(int(q.get("limit", 1000)))
        return [self._earning(q["symbol"], r) for r in e.itertuples()]

    @staticmethod
    def _earning(symbol, r):
        return {"symbol": symbol, "date": str(r.announce_date.date()), "epsActual": r.eps_actual,
                "epsEstimated": r.eps_estimate, "revenueActual": r.revenue_actual,
                "revenueEstimated": r.revenue_estimate, "lastUpdated": str(r.announce_date.date())}

    def _grades(self, q):
        g = self.ratings[(self.ratings["sid"] == self._sid(q["symbol"])) & (self.ratings["date"] <= self._ts())]
        return [self._grade(q["symbol"], r) for r in g.sort_values("date", ascending=False).itertuples()]

    def _grades_latest_news(self, q):
        """Market-wide grade news, newest first, paged. The publish time is 10:00 US Eastern that day (14:00 or 15:00 UTC)."""
        symbol = self._listed()["symbol_fmp"]
        g = self.ratings[(self.ratings["date"] <= self._ts()) & self.ratings["sid"].isin(symbol.index)]
        g = g.sort_values(["date", "sid"], ascending=False)
        page, limit = int(q.get("page", 0)), int(q.get("limit", 100))
        out = []
        for r in g.iloc[page * limit:(page + 1) * limit].itertuples():
            x = self._grade(symbol[r.sid], r)
            x["publishedDate"] = f"{x.pop('date')}T15:00:00.000Z"
            out.append(x)
        return out

    @staticmethod
    def _grade(symbol, r):
        return {"symbol": symbol, "date": str(r.date.date()), "gradingCompany": r.firm, "previousGrade": r.from_grade,
                "newGrade": r.to_grade, "action": r.action}

    def _analyst_estimates(self, q):
        """One row per period of the "current" consensus: the latest snapshot in the world on or before today. Period-end descending."""
        freq = "Q" if q["period"] == "quarter" else "A"
        e = self.estimates[(self.estimates["sid"] == self._sid(q["symbol"])) & (self.estimates["freq"] == freq)
                           & (self.estimates["date"] <= self._ts())]
        e = e.sort_values("date").drop_duplicates("period_end", keep="last").sort_values("period_end", ascending=False)
        return [{"symbol": q["symbol"], "date": str(r.period_end.date()), "epsAvg": r.eps_avg, "epsHigh": r.eps_high,
                 "epsLow": r.eps_low, "revenueAvg": r.revenue_avg, "numAnalystsEps": int(r.n_analysts),
                 "numAnalystsRevenue": int(r.n_analysts)} for r in e.head(int(q.get("limit", 100))).itertuples()]

    def _delisted_companies(self, q):
        if int(q.get("page", 0)) > 0:
            return []
        d = self.delisted[self.delisted["last_date"] < self._ts()]
        last = self.sym.sort_values("start_date").drop_duplicates("sid", keep="last").set_index("sid")["symbol_fmp"]
        return [{"symbol": last[r.sid], "companyName": "", "exchange": "NASDAQ", "ipoDate": "2000-01-03",
                 "delistedDate": str(r.last_date.date())} for r in d.itertuples()]

    def _historical_price_eod__dividend_adjusted(self, q):
        """Dividend-adjusted price: daily return = (close + dividend going ex that day) x that day's split ratio / previous close - 1, and the last day's adjusted price equals its close."""
        sid = self._sid(q["symbol"])
        p = self.px[(self.px["sid"] == sid) & (self.px["date"] <= self._ts())].sort_values("date").set_index("date")
        if p.empty:
            return []
        ratio = self.splits[self.splits["sid"] == sid].set_index("date")["ratio"].reindex(p.index).fillna(1.0)
        div = self.dividends[self.dividends["sid"] == sid].set_index("ex_date")["amount"].reindex(p.index).fillna(0.0)
        growth = ((p["close"] + div) * ratio / p["close"].shift()).fillna(1.0)
        adj = growth.cumprod()
        adj = adj / adj.iloc[-1] * p["close"].iloc[-1]
        keep = (adj.index >= pd.Timestamp(q["from"])) & (adj.index <= pd.Timestamp(q["to"]))
        return [{"symbol": q["symbol"], "date": str(d.date()), "adjClose": float(v)}
                for d, v in adj[keep].sort_index(ascending=False).items()]
