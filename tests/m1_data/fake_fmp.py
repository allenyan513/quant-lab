"""一个假的 FMP：拿 M0 的假数据当"世界"，按 FMP 的接口和字段名把它吐出来。

用法：fake = FakeFmp(world, today)；fmp = fake.client()。world 是 make_store 造的数据目录，today 是"今天"：
假 FMP 只给得出 today 及以前的数据，就像真的 FMP 一样。把 today 往后拨，就是过了几天。

它模拟了真 FMP 的这些脾气（docs/milestones/M0-findings.md）：
- 历史价格的字段名是 adjOpen / adjClose，内容是原始价。
- 报表只给当前的版本（重述以后给新数字，接收时间不变）；占位的接收时间等于报告期末。
- 代码改了以后，旧代码查不到，历史挂在新代码下面。
- 批量接口返回 402。
"""
import json
from datetime import date

import httpx
import pandas as pd

from quantlab.data.fmp import FmpClient
from quantlab.data.ingest.statements import FIELD_MAP

EXCHANGE_SHORT = {"NASDAQ": "NASDAQ", "NYSE": "NYSE", "NYSE Arca": "AMEX"}


class FakeFmp:
    def __init__(self, world, today: date):
        self.today = today
        self.calls: list[tuple[str, dict]] = []
        self.fail_symbols: set[str] = set()         # 这些代码的历史价格接口返回 500
        self.fail_after: int | None = None          # 第 N 次调用之后全部返回 500（模拟中途断掉）
        self.hide_from_screener: set[str] = set()   # 筛选器漏掉这些代码（像真 FMP 漏掉 GOOGL）
        r = world.read
        self.sec = r("securities").set_index("sid")
        self.sym = r("symbols")
        self.px = r("prices_daily")
        self.cap = r("market_cap")
        self.splits, self.dividends = r("splits"), r("dividends")
        self.st = r("statements")
        self.earn = r("earnings")

    def client(self, **kw) -> FmpClient:
        return FmpClient("假密钥", rate=10 ** 9, transport=httpx.MockTransport(self._handle), sleep=lambda s: None, **kw)

    # —— 世界在 today 的样子 ——

    def _ts(self):
        return pd.Timestamp(self.today)

    def _listed(self) -> pd.DataFrame:
        """today 这天在交易的证券和它们当时的代码。"""
        t = self._ts()
        y = self.sym[(self.sym["start_date"] <= t) & (self.sym["end_date"].isna() | (self.sym["end_date"] >= t))]
        s = self.sec[(self.sec["first_date"] <= t) & (self.sec["last_date"].isna() | (self.sec["last_date"] >= t))]
        return s.join(y.set_index("sid")[["symbol_fmp"]], how="inner")

    def _sid(self, symbol: str):
        """FMP 只认现在的代码。退市的证券用它最后的代码还查得到。"""
        t = self._ts()
        y = self.sym[(self.sym["symbol_fmp"] == symbol) & (self.sym["start_date"] <= t)
                     & (self.sym["end_date"].isna() | (self.sym["end_date"] >= t))]
        return int(y["sid"].iloc[0]) if len(y) else None

    # —— 接口 ——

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
        return out if isinstance(out, httpx.Response) else httpx.Response(200, content=json.dumps(out, default=str))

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
        return [{"symbol": q["symbol"], "companyName": r["name"], "exchange": EXCHANGE_SHORT[r["exchange"]],
                 "cik": r["cik"], "isAdr": bool(r["is_adr"]), "isEtf": r["security_type"] == "etf", "isFund": False,
                 "ipoDate": str(r["first_date"].date())}]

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
        first_known = s.sort_values("version").drop_duplicates("period_end")          # 接收时间是第一版的
        s = s.sort_values("version").drop_duplicates("period_end", keep="last")       # 数字是现在的版本
        s = s.sort_values("period_end", ascending=False).head(int(q["limit"]))
        accepted = first_known.set_index("period_end")
        out = []
        for r in s.to_dict("records"):
            first = accepted.loc[r["period_end"]]
            when = r["period_end"] if first["known_imputed"] else first["accepted_at"]      # 占位值：等于报告期末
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
        return [{"symbol": symbol[r.sid], "date": str(r.announce_date.date()), "epsActual": r.eps_actual,
                 "epsEstimated": r.eps_estimate} for r in e.itertuples() if r.sid in symbol.index]
