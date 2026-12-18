"""FMP as a QuantLab data source: which endpoint answers each dataset (the fields are read in parse.py).

QuantLab is built on FMP's Premium plan: it offers every dataset. A history endpoint returns at most 5,000 rows a call,
so long ranges go in date windows (client.date_windows); a call that fails for one security leaves that code in the
answer's failed list.
"""
from datetime import date, timedelta

import pandas as pd

from quantlab.core.errors import QuantLabError
from quantlab.data.ingest import securities
from quantlab.data.providers.base import COLUMNS, Fetched, Provider, chunks

from . import parse
from .client import BATCH_SYMBOLS, FmpClient, Restricted, date_windows

EXCHANGES = ("NASDAQ", "NYSE", "AMEX")
# Codes the screener misses. On 2026-11-18 we compared against the old system's stock universe that day (2,683 stocks):
# apart from closed-end funds (never rated anyway), the misses are mainly the other share class of dual-class companies
# (the screener keeps only one class per company), plus two or three of unknown cause. Add newly found escapees here.
EXTRA = ["GOOGL", "FOXA", "HEI-A", "LBTYA", "NWSA", "UAA", "ITGR", "INDV", "QNCX"]
PERIOD = {"Q": "quarter", "A": "annual"}
STATEMENT_ENDPOINTS = {"income": "income-statement", "balance": "balance-sheet-statement",
                       "cashflow": "cash-flow-statement"}
# the estimates endpoint returns by period end in descending order: the farthest future first. To reach the latest
# period, ask for a few more rows
ESTIMATE_LIMIT = {"Q": 16, "A": 6}
NEWS_PAGE, MAX_PAGES = 100, 30
FX_ENDPOINT = "historical-price-eod/light"
# One call returns at most 5,000 rows. FX has more rows per year than stocks (some currencies have weekend rows too, up
# to about 365 a year), so each window is counted in calendar days: date_windows converts at 252 rows a year, so here
# we give 5,000 x 252 / 366
FX_WINDOW = 3400
TREASURY_ENDPOINT = "treasury-rates"
TREASURY_WINDOW = 80                 # trading days per call: date_windows makes that 85 calendar days; FMP allows at most 90
DELISTED_PAGES = 500
PROBE = "AAPL"                      # a security every plan covers
# the requests a first load makes, counted in the loaders on 2026-12-14
CALLS_PER_SECURITY = 13             # profile 1, prices 1, splits and dividends 2, caps 1, statements 3, annual 3,
                                    # earnings 1, ratings 1 (prices and caps: one more each per extra date window)
CALLS_PER_DELISTED = 14             # the same, and its prices asked twice (to match it, then from the batch)
DELISTED_LIST_CALLS = 175           # FMP's delisted list, 100 a page: 17,315 entries on 2026-12-14


class FmpProvider(Provider):
    name = "fmp"
    title = "FMP"
    datasets = frozenset(COLUMNS)

    def __init__(self, client: FmpClient):
        self.fmp = client

    @classmethod
    def from_settings(cls, settings, budget: bool = True) -> "FmpProvider":
        """budget=False: no daily traffic limit (the first load: the 10 GB a day guard would stop it halfway)."""
        if not settings.fmp_api_key:
            raise QuantLabError("No FMP key: QUANTLAB_FMP_API_KEY is empty",
                                fix="put your own key from financialmodelingprep.com in .env (cp .env.example .env)")
        limit = int(settings.fmp_budget_gb * 1024 ** 3) if budget else None
        return cls(FmpClient(settings.fmp_api_key, settings.fmp_rate, limit))

    @property
    def calls(self) -> int:
        return self.fmp.calls

    @property
    def bytes(self) -> int:
        return self.fmp.bytes

    @property
    def rate(self) -> int:
        return self.fmp.rate

    def set_recorder(self, recorder) -> None:
        self.fmp.set_recorder(recorder)

    def set_progress(self, progress) -> None:
        self.fmp.set_progress(progress)

    def set_answers(self, answers) -> None:
        self.fmp.set_answers(answers)

    def close(self) -> None:
        self.fmp.close()

    # -- Running --

    def probe(self, first: date) -> None:
        """A few cheap calls before hours of them: the key works, the plan has every endpoint the load uses, and its
        history reaches `first`."""
        calls = [("profile", {"symbol": PROBE}),
                 ("income-statement", {"symbol": PROBE, "period": "quarter", "limit": "1"}),
                 ("historical-market-capitalization", {"symbol": PROBE, "from": "2024-01-02", "to": "2024-01-31"}),
                 ("earnings", {"symbol": PROBE, "limit": "1"}),
                 ("grades", {"symbol": PROBE}),
                 ("delisted-companies", {"page": "0", "limit": "1"})]
        for endpoint, params in calls:
            try:
                self.fmp.get(endpoint, **params)
            except Restricted:
                raise QuantLabError(f"Your FMP plan does not include {endpoint}, which the load needs",
                                    fix="see which plan includes it on financialmodelingprep.com (QuantLab is built on the Premium plan)") from None
            except QuantLabError as e:
                text = str(e)
                if "Invalid API KEY" in text or "401" in text or "403" in text:
                    raise QuantLabError("FMP refused the key in QUANTLAB_FMP_API_KEY", fix="check the key in .env") from None
                raise
        spy = self.fmp.get("historical-price-eod/non-split-adjusted", symbol="SPY",
                           **{"from": first.isoformat(), "to": (first + timedelta(days=31)).isoformat()})
        if not spy:
            raise QuantLabError(f"Your FMP plan has no prices for {first}: its history starts later",
                                fix="ask for fewer --years (your plan's history starts later)")

    def estimate_calls(self, securities: int, delisted: int, first: date, last: date) -> int:
        windows = 2 * (len(date_windows(first, last)) - 1)      # prices and caps: one call per window of ~19 years
        return securities * (CALLS_PER_SECURITY + windows) + delisted * (CALLS_PER_DELISTED + windows) + DELISTED_LIST_CALLS

    # -- Securities --

    def listing(self) -> pd.DataFrame:
        """Stocks trading today on the three exchanges (company-screener, no ETFs or funds), plus EXTRA."""
        rows = []
        for exchange in EXCHANGES:
            got = self.fmp.get("company-screener", exchange=exchange, isEtf="false", isFund="false",
                               isActivelyTrading="true", limit="10000")
            rows += [{"symbol": x["symbol"], "name": x.get("companyName"), "exchange": x.get("exchangeShortName") or exchange,
                      "is_etf": bool(x.get("isEtf")), "is_fund": bool(x.get("isFund"))} for x in got if x.get("symbol")]
        seen = {r["symbol"] for r in rows}
        rows += [{"symbol": s, "name": None, "exchange": None, "is_etf": False, "is_fund": False}
                 for s in EXTRA if s not in seen]
        return pd.DataFrame(rows, columns=COLUMNS["listing"]).drop_duplicates("symbol").reset_index(drop=True)

    def profiles(self, codes: list[str]) -> pd.DataFrame:
        """One profile call per code; those that could not be fetched are not in the answer."""
        rows = []
        for params, got in self.fmp.get_many("profile", [{"symbol": s} for s in codes]):
            if not got:
                continue
            p = got[0]
            rows.append({"symbol": params["symbol"], "name": p.get("companyName"), "exchange": p.get("exchange"),
                         "cik": securities.clean_cik(p.get("cik")), "is_adr": bool(p.get("isAdr")),
                         "is_etf": bool(p.get("isEtf")), "is_fund": bool(p.get("isFund")),
                         "ipo_date": p.get("ipoDate") or None, "sector": p.get("sector") or None,
                         "industry": p.get("industry") or None})
        return pd.DataFrame(rows, columns=COLUMNS["profiles"])

    def symbol_changes(self) -> pd.DataFrame:
        got = self.fmp.get("symbol-change", limit="500")
        return pd.DataFrame([{"date": x.get("date"), "old": x.get("oldSymbol"), "new": x.get("newSymbol")} for x in got],
                            columns=COLUMNS["symbol_changes"])

    def delisted(self) -> pd.DataFrame:
        """FMP's whole delisted list, 100 a page (all exchanges; the caller keeps the US ones)."""
        rows = []
        for page in range(DELISTED_PAGES):
            got = self.fmp.get("delisted-companies", page=str(page), limit="100")
            if not got:
                break
            rows += [{"symbol": x.get("symbol"), "name": x.get("companyName"), "exchange": x.get("exchange"),
                      "delisted_date": (x.get("delistedDate") or "")[:10]} for x in got]
        return pd.DataFrame(rows, columns=COLUMNS["delisted"])

    # -- Prices --

    def prices(self, symbols, first, last) -> Fetched:
        """historical-price-eod/non-split-adjusted, one call per security per date window."""
        frames, failed = [], []
        for lo, hi in date_windows(first, last):
            params = [{"symbol": s, "from": lo.isoformat(), "to": hi.isoformat()} for s in symbols]
            for p, got in self.fmp.get_many("historical-price-eod/non-split-adjusted", params):
                if got is None:
                    failed.append(p["symbol"])
                elif got:
                    frames.append(parse.price_rows(symbols[p["symbol"]], got))
        out = parse.concat(frames, parse.PRICE_COLUMNS)
        out = out[pd.to_datetime(out["date"]) <= pd.Timestamp(last)]      # FMP has served a row dated years ahead (#332 item 61)
        return out, sorted(set(failed))

    def adjusted(self, symbols, first, last) -> pd.DataFrame:
        """historical-price-eod/dividend-adjusted: FMP's own split- and dividend-adjusted closes."""
        params = [{"symbol": s, "from": first.isoformat(), "to": last.isoformat()} for s in symbols]
        frames = []
        for p, got in self.fmp.get_many("historical-price-eod/dividend-adjusted", params):
            if got:
                d = pd.DataFrame(got)
                if "adjClose" in d and "date" in d:
                    frames.append(pd.DataFrame({"sid": symbols[p["symbol"]], "date": pd.to_datetime(d["date"]),
                                                "close": pd.to_numeric(d["adjClose"], errors="coerce")}))
        return parse.concat(frames, COLUMNS["adjusted"])

    def quotes(self, symbols) -> pd.DataFrame:
        """batch-quote, BATCH_SYMBOLS codes a call: today's market cap (the live quote, not the historical series, so
        only good for spotting who has grown)."""
        params = [{"symbols": ",".join(part)} for part in chunks(sorted(symbols), BATCH_SYMBOLS)]
        rows = [{"sid": symbols[x["symbol"]], "market_cap": x.get("marketCap")}
                for _, got in self.fmp.get_many("batch-quote", params) if got for x in got if x.get("symbol") in symbols]
        out = pd.DataFrame(rows, columns=["sid", "market_cap"])
        return out.assign(market_cap=pd.to_numeric(out["market_cap"], errors="coerce"))

    def actions(self, symbols, first, last):
        """All splits and dividends of each security (two calls each), kept first..last."""
        splits = [parse.split_rows(symbols[p["symbol"]], got) for p, got in
                  self.fmp.get_many("splits", [{"symbol": s} for s in symbols]) if got]
        dividends = [parse.dividend_rows(symbols[p["symbol"]], got) for p, got in
                     self.fmp.get_many("dividends", [{"symbol": s} for s in symbols]) if got]
        return parse._between(splits, "date", first, last, COLUMNS["splits"]), \
            parse._between(dividends, "ex_date", first, last, COLUMNS["dividends"])

    def recent_actions(self, symbols, first, last):
        """The whole market's splits and dividends first..last: the calendar endpoints, one call each."""
        span = {"from": first.isoformat(), "to": last.isoformat()}
        s = [x for x in self.fmp.get("splits-calendar", **span) if x.get("symbol") in symbols]
        d = [x for x in self.fmp.get("dividends-calendar", **span) if x.get("symbol") in symbols]
        splits = [parse.split_rows(symbols[sym], rows) for sym, rows in parse._by_symbol(s).items()]
        dividends = [parse.dividend_rows(symbols[sym], rows) for sym, rows in parse._by_symbol(d).items()]
        return parse._between(splits, "date", first, last, COLUMNS["splits"]), \
            parse._between(dividends, "ex_date", first, last, COLUMNS["dividends"])

    def market_caps(self, symbols, first, last) -> pd.DataFrame:
        """historical-market-capitalization, one call per security per date window. Not market-capitalization-batch:
        like the live quote, 14% of securities disagree with the historical endpoint (Canadian banks in CAD, BRK-B
        counting only B shares, TSLA 20% too high), found in the 2026-11-18 whole-market comparison."""
        frames = []
        for lo, hi in date_windows(first, last):
            params = [{"symbol": s, "from": lo.isoformat(), "to": hi.isoformat()} for s in symbols]
            for p, got in self.fmp.get_many("historical-market-capitalization", params):
                if got:
                    d = pd.DataFrame(got)
                    frames.append(pd.DataFrame({"sid": symbols[p["symbol"]], "date": pd.to_datetime(d["date"]),
                                                "market_cap": pd.to_numeric(d["marketCap"], errors="coerce")}))
        return parse.concat(frames, COLUMNS["market_caps"])

    # -- Fundamentals and events --

    def statements(self, symbols, freq="Q", limit=16) -> Fetched:
        """The three statement tables of each security (three calls), merged into one row per period."""
        raw: dict[str, dict[str, list]] = {s: {} for s in symbols}
        failed = set()
        for kind, endpoint in STATEMENT_ENDPOINTS.items():
            params = [{"symbol": s, "period": PERIOD[freq], "limit": str(limit)} for s in symbols]
            for p, got in self.fmp.get_many(endpoint, params):
                if got is None:
                    failed.add(p["symbol"])
                else:
                    raw[p["symbol"]][kind] = got
        frames = [parse.statement_rows(symbols[s], freq, r.get("income", []), r.get("balance", []), r.get("cashflow", []))
                  for s, r in raw.items() if s not in failed]
        return parse.concat(frames, parse.STATEMENT_COLUMNS), sorted(failed)

    def earnings(self, symbols, limit: int = 120) -> Fetched:
        """The last `limit` announcements of each security, one call each."""
        frames, failed = [], []
        for p, got in self.fmp.get_many("earnings", [{"symbol": s, "limit": str(limit)} for s in symbols]):
            if got is None:
                failed.append(p["symbol"])
            elif got:
                frames.append(parse.earning_rows(symbols[p["symbol"]], got))
        return parse.concat(frames, parse.EARNING_COLUMNS), sorted(failed)

    def earnings_between(self, symbols, first, last) -> pd.DataFrame:
        """The whole market's announcements first..last: earnings-calendar, one call."""
        got = self.fmp.get("earnings-calendar", **{"from": first.isoformat(), "to": last.isoformat()})
        return parse.calendar_rows(got, symbols)

    def ratings(self, symbols) -> Fetched:
        """The full rating history of each security (grades), one call each."""
        frames, failed = [], []
        for p, got in self.fmp.get_many("grades", [{"symbol": s} for s in symbols]):
            if got is None:
                failed.append(p["symbol"])
            elif got:
                frames.append(parse.rating_rows(symbols[p["symbol"]], got))
        return _ratings(frames), sorted(failed)

    def ratings_since(self, symbols, since) -> pd.DataFrame:
        """The whole market's rating news from since on: grades-latest-news, 100 a page, newest first, until a page is
        older than since."""
        by_symbol: dict[str, list[dict]] = {}
        for page in range(MAX_PAGES):
            got = self.fmp.get("grades-latest-news", page=str(page), limit=str(NEWS_PAGE))
            if not got:
                break
            oldest = None
            for x in got:
                day = parse._news_day(x.get("publishedDate"))
                if day is None:
                    continue
                oldest = day if oldest is None else min(oldest, day)
                if day >= since and x.get("symbol") in symbols:
                    by_symbol.setdefault(x["symbol"], []).append({**x, "date": day.isoformat()})
            if oldest is not None and oldest < since:
                break
        return _ratings([parse.rating_rows(symbols[s], rows) for s, rows in by_symbol.items()])

    def estimates(self, symbols, day) -> Fetched:
        """Today's consensus (analyst-estimates), quarterly and annual: two calls per security."""
        frames, failed = [], set()
        for freq in ("Q", "A"):
            params = [{"symbol": s, "period": PERIOD[freq], "limit": str(ESTIMATE_LIMIT[freq])} for s in symbols]
            for p, got in self.fmp.get_many("analyst-estimates", params):
                if got is None:
                    failed.add(p["symbol"])
                elif got:
                    frames.append(parse.estimate_rows(symbols[p["symbol"]], freq, got, day))
        return parse.concat(frames, parse.ESTIMATE_COLUMNS), sorted(failed)

    def fx(self, currencies, first, last) -> Fetched:
        """USD*** daily bars, one call per currency per window, stored as their reciprocal."""
        frames, failed = [], set()
        for lo, hi in date_windows(first, last, FX_WINDOW):
            params = [{"symbol": f"USD{c}", "from": lo.isoformat(), "to": hi.isoformat()} for c in currencies]
            for p, got in self.fmp.get_many(FX_ENDPOINT, params):
                if got is None:
                    failed.add(p["symbol"][3:])
                elif got:
                    frames.append(parse.fx_rows(p["symbol"][3:], got))
        out = parse.concat(frames, parse.FX_COLUMNS)
        return (out.drop_duplicates(["currency", "date"]) if len(out) else out), sorted(failed)


    def treasury(self, first, last) -> Fetched:
        """treasury-rates, one call per window of at most 90 days."""
        windows = date_windows(first, last, TREASURY_WINDOW)
        params = [{"from": lo.isoformat(), "to": hi.isoformat()} for lo, hi in windows]
        frames, failed = [], []
        for p, got in self.fmp.get_many(TREASURY_ENDPOINT, params):
            if got is None:
                failed.append(f"{p['from']}..{p['to']}")
            elif got:
                frames.append(parse.treasury_rows(got))
        out = parse.concat(frames, parse.TREASURY_COLUMNS)
        return (out.drop_duplicates("date").sort_values("date").reset_index(drop=True) if len(out) else out), failed


def _ratings(frames: list[pd.DataFrame]) -> pd.DataFrame:
    out = parse.concat(frames, parse.RATING_COLUMNS)
    return out.drop_duplicates(["sid", "date", "firm"], keep="first") if len(out) else out

