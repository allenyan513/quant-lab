"""A provider that serves another QuantLab data directory as it stood on one day: the reference adapter.

It shows the whole interface (quantlab/data/providers/base.py) at its smallest, with no network and no source quirks:
every answer is rows of the other directory's tables, cut to what was knowable on `today`, with the sids of the data
being filled put on them. Tests use it over the fake data (quantlab/testing/fixtures.py); it can also seed one data
directory from another.

`leave_out` drops optional datasets, to see how the loaders get on without them.
"""
from datetime import date

import pandas as pd

from quantlab.data.providers.base import COLUMNS, REQUIRED, Fetched, Provider, empty
from quantlab.data.store import Store


class MemoryProvider(Provider):
    name = "memory"
    title = "another QuantLab data directory"

    def __init__(self, source: Store, today: date, leave_out: frozenset[str] | set[str] = frozenset()):
        if set(leave_out) & REQUIRED:
            raise ValueError(f"required datasets can't be left out: {sorted(set(leave_out) & REQUIRED)}")
        self.source, self.today = source, pd.Timestamp(today)
        self.datasets = frozenset(COLUMNS) - frozenset(leave_out) - {"adjusted"}
        r = source.read
        self._sec = r("securities").set_index("sid")
        self._sym = r("symbols")
        self._tables = {}
        self.calls = 0

    def _t(self, name: str) -> pd.DataFrame:
        if name not in self._tables:
            self._tables[name] = self.source.read(name) if self.source.has(name) else pd.DataFrame()
        return self._tables[name]

    # -- codes --

    def _code_map(self) -> pd.Series:
        """code -> the source's sid, as of today: each security's latest code (a delisted one keeps its last code, an
        old code before a rename is not found, as at most sources)."""
        y = self._sym[self._sym["start_date"] <= self.today].sort_values("start_date").drop_duplicates("sid", keep="last")
        return pd.Series(y["sid"].to_numpy(), index=y["symbol_fmp"].to_numpy())

    def _rows(self, table: str, symbols: dict[str, int], date_col: str | None, first=None, last=None) -> Fetched:
        """Rows of table for these codes, sid replaced by the caller's, cut to first..last on date_col and to today."""
        self.calls += 1
        codes = self._code_map()
        theirs = {int(codes[c]): sid for c, sid in symbols.items() if c in codes.index}
        failed = sorted(c for c in symbols if c not in codes.index)
        t = self._t(table)
        if t.empty:
            return t, failed
        t = t[t["sid"].isin(theirs)]
        if "known_date" in t:
            t = t[t["known_date"] <= self.today]
        if date_col is not None:
            if first is not None:
                t = t[t[date_col] >= pd.Timestamp(first)]
            if last is not None:
                t = t[t[date_col] <= pd.Timestamp(last)]
        return t.assign(sid=t["sid"].map(theirs)).reset_index(drop=True), failed

    # -- Securities --

    def _alive(self) -> pd.DataFrame:
        s = self._sec
        alive = (s["first_date"] <= self.today) & (s["last_date"].isna() | (s["last_date"] >= self.today))
        codes = self._code_map()
        now = pd.Series(codes.index, index=codes.to_numpy())          # source sid -> current code
        return s[alive].assign(symbol=now.reindex(s[alive].index).to_numpy()).dropna(subset=["symbol"])

    def listing(self) -> pd.DataFrame:
        self.calls += 1
        a = self._alive()
        a = a[a["security_type"] != "etf"]
        return pd.DataFrame({"symbol": a["symbol"], "name": a["name"], "exchange": a["exchange"],
                             "is_etf": False, "is_fund": False}, columns=COLUMNS["listing"]).reset_index(drop=True)

    def profiles(self, codes: list[str]) -> pd.DataFrame:
        self.calls += 1
        known = self._code_map()
        sectors = self._t("sectors")
        rows = []
        for c in codes:
            if c not in known.index:
                continue
            sid = int(known[c])
            r = self._sec.loc[sid]
            sec = sectors[(sectors["sid"] == sid) & (sectors["known_date"] <= self.today)].sort_values("date").tail(1) \
                if len(sectors) else sectors
            rows.append({"symbol": c, "name": r["name"], "exchange": r["exchange"], "cik": r["cik"],
                         "is_adr": bool(r["is_adr"]), "is_etf": r["security_type"] == "etf", "is_fund": False,
                         "ipo_date": str(r["first_date"].date()),
                         "sector": sec["sector"].iloc[0] if len(sec) else None,
                         "industry": sec["industry"].iloc[0] if len(sec) else None})
        return pd.DataFrame(rows, columns=COLUMNS["profiles"])

    def symbol_changes(self) -> pd.DataFrame:
        y = self._sym.sort_values(["sid", "start_date"])
        prev = y.groupby("sid")["symbol_fmp"].shift()
        y = y[prev.notna() & (y["start_date"] <= self.today)]
        return pd.DataFrame({"date": y["start_date"], "old": prev[y.index], "new": y["symbol_fmp"]},
                            columns=COLUMNS["symbol_changes"]).reset_index(drop=True)

    def delisted(self) -> pd.DataFrame:
        if "delisted" not in self.datasets:
            return empty("delisted")
        self.calls += 1
        d = self._t("delistings")
        d = d[d["last_date"] < self.today] if len(d) else d
        last = self._sym.sort_values("start_date").drop_duplicates("sid", keep="last").set_index("sid")["symbol_fmp"]
        return pd.DataFrame({"symbol": [last[s] for s in d["sid"]], "name": [self._sec.at[s, "name"] for s in d["sid"]],
                             "exchange": [self._sec.at[s, "exchange"] for s in d["sid"]],
                             "delisted_date": d["last_date"].dt.date.astype(str).to_numpy()}, columns=COLUMNS["delisted"])

    # -- Prices --

    def prices(self, symbols, first, last) -> Fetched:
        return self._rows("prices_daily", symbols, "date", first, last)

    def quotes(self, symbols) -> pd.DataFrame:
        """Each security's last market cap up to today, as a live quote would give it."""
        rows, _ = self._rows("market_cap", symbols, "date", last=self.today)
        if rows.empty:
            return pd.DataFrame(columns=["sid", "market_cap"])
        return rows.sort_values("date").drop_duplicates("sid", keep="last")[["sid", "market_cap"]].reset_index(drop=True)

    def actions(self, symbols, first, last):
        splits, _ = self._rows("splits", symbols, "date", first, last)
        dividends, _ = self._rows("dividends", symbols, "ex_date", first, last)
        return splits, dividends

    def market_caps(self, symbols, first, last) -> pd.DataFrame:
        if "market_caps" not in self.datasets:
            return empty("market_caps")
        rows, _ = self._rows("market_cap", symbols, "date", first, last)
        return rows[COLUMNS["market_caps"]] if len(rows) else empty("market_caps")

    # -- Fundamentals and events --

    def statements(self, symbols, freq="Q", limit=16) -> Fetched:
        rows, failed = self._rows("statements", symbols, None)
        if rows.empty:
            return empty("statements"), failed
        rows = rows[(rows["freq"] == freq) & (rows["version"] == 1)]
        rows = rows.sort_values("period_end").groupby("sid").tail(limit)
        return rows[COLUMNS["statements"]].reset_index(drop=True), failed

    def earnings(self, symbols) -> Fetched:
        if "earnings" not in self.datasets:
            return empty("earnings"), []
        return self._rows("earnings", symbols, "announce_date")

    def ratings(self, symbols) -> Fetched:
        if "ratings" not in self.datasets:
            return empty("ratings"), []
        return self._rows("ratings", symbols, "date")

    def estimates(self, symbols, day) -> Fetched:
        if "estimates" not in self.datasets:
            return empty("estimates"), []
        rows, failed = self._rows("estimates", symbols, "date", None, day)
        if rows.empty:
            return empty("estimates"), failed
        latest = rows[rows["date"] == rows.groupby("sid")["date"].transform("max")]
        return latest.assign(date=pd.Timestamp(day), known_date=pd.Timestamp(day))[COLUMNS["estimates"]], failed

    def treasury(self, first, last) -> Fetched:
        if "treasury" not in self.datasets:
            return empty("treasury"), []
        self.calls += 1
        t = self._t("treasury_daily")
        if t.empty:
            return empty("treasury"), [f"{first}..{last}"]
        t = t[(t["date"] >= pd.Timestamp(first)) & (t["date"] <= pd.Timestamp(last)) & (t["date"] <= self.today)]
        return t[COLUMNS["treasury"]].reset_index(drop=True), []

    def fx(self, currencies, first, last) -> Fetched:
        if "fx" not in self.datasets:
            return empty("fx"), []
        self.calls += 1
        t = self._t("fx_daily")
        if t.empty:
            return empty("fx"), list(currencies)
        t = t[t["currency"].isin(currencies) & (t["date"] >= pd.Timestamp(first)) & (t["date"] <= pd.Timestamp(last))
              & (t["date"] <= self.today)]
        return t[COLUMNS["fx"]].reset_index(drop=True), sorted(set(currencies) - set(t["currency"]))

