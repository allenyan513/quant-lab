"""The algorithm's runtime "environment": clock, DataPortal, ticker resolution, caches of the cross-section and the last daily bar, log.

The engine (loop.Engine) and the research environment (research_book.ResearchBook) each have one, and the algorithm gets data only through it.
**The algorithm cannot reach the Store**: every read goes through self.portal, and self.portal is always base.at(current time).

Caches are keyed by "the last visible trading day" (visible_through): within the same visible day the data does not change when the time changes.
"""
from __future__ import annotations

from datetime import UTC, date, datetime, time

import pandas as pd

from quantlab.core import NY
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

from . import fundamental as fund
from .symbol import Resolver, Symbol


class Context(Resolver):
    live_mode: bool = False
    warming_up: bool = False                          # loop.Engine during set_warm_up's days: orders are refused (brokerage.py)

    def __init__(self, store: Store, now: datetime | None = None):
        self.use(store)
        self._now = self.base.as_of if now is None else _aware(now)
        self._symbols: dict[int, Symbol] = {}

    def use(self, store: Store) -> None:
        """The data everything is read from. Called again with newer data by a live session, whose strategy stays in memory
        while the data gains a day (loop.Engine.live_step): what was read from the old data is dropped, the clock stays."""
        self.store = store
        self.base = DataPortal(store)                 # as_of=None: everything visible. Used only to derive at(), not handed to the algorithm directly
        self._portal: DataPortal | None = None
        self._day_cache: dict[date, dict] = {}

    # -- Clock --

    @property
    def now(self) -> datetime:
        return self._now

    @property
    def algo_time(self) -> datetime:
        """The time the algorithm sees: US Eastern, without a timezone."""
        return self._now.replace(tzinfo=None)

    @property
    def utc_time(self) -> datetime:
        return self._now.astimezone(UTC).replace(tzinfo=None)

    def set_time(self, at: datetime) -> None:
        at = _aware(at)
        if at != self._now:
            self._now = at
            self._portal = None                       # at() only when needed: moments with no events do not touch data

    @property
    def portal(self) -> DataPortal:
        if self._portal is None:
            self._portal = self.base.at(self._now)
        return self._portal

    @property
    def visible_through(self) -> date:
        return self.portal.visible_through

    def _day(self) -> dict:
        vt = self.visible_through
        c = self._day_cache.get(vt)
        if c is None:
            self._day_cache = {vt: {}}                # keep only the current visible day's
            c = self._day_cache[vt]
        return c

    def day_cache(self, name: str) -> dict:
        """A dict kept only while the visible day stays the same (gone when the clock moves): for work several calls of
        one moment share, such as the closes the phases of one retrain read."""
        return self._day().setdefault(name, {})

    def has_bar(self, sid: int) -> bool:
        """Whether the last daily bar of this security is already cached for the current visible day."""
        return int(sid) in self._day().get("bars", {})

    @property
    def data_last_day(self) -> date | None:
        days = self.base.sessions()
        return days[-1] if days else None

    # -- Tickers -- (symbol.Resolver)

    def _tickers(self) -> dict[int, str]:
        c = self._day()
        if "tickers" not in c:
            s = self.portal.securities()["symbol_pub"].dropna()
            c["tickers"] = {int(k): str(v) for k, v in s.items()}
            c["by_ticker"] = None
        return c["tickers"]

    def ticker(self, sid: int) -> str | None:
        return self._tickers().get(int(sid))

    def sid(self, ticker: str) -> int | None:
        self._tickers()
        c = self._day()
        if c["by_ticker"] is None:
            found = self.portal.sids(list(set(c["tickers"].values())))
            c["by_ticker"] = {str(k): int(v) for k, v in found.items()}
        return c["by_ticker"].get(str(ticker).upper())

    def symbol_of(self, sid: int) -> Symbol:
        sid = int(sid)
        s = self._symbols.get(sid)
        if s is None:
            s = self._symbols[sid] = Symbol(sid, self.ticker(sid) or f"QL{sid}")
        return s

    def symbol(self, ticker: str) -> Symbol:
        if isinstance(ticker, Symbol):
            return ticker
        sid = self.sid(ticker)
        return self.symbol_of(sid) if sid is not None else Symbol(None, str(ticker).upper())

    # -- Cross-section and fundamental objects --

    def section(self) -> fund.Section:
        c = self._day()
        if "section" not in c:
            c["section"] = fund.Section(fund.cross_section(self.portal), self.symbol_of)
        return c["section"]

    def fundamentals_of(self, symbols) -> list[fund.Fundamental | None]:
        sec = self.section()
        out = []
        for s in symbols:
            s = self.symbol(s) if isinstance(s, str) else s
            sid = s.id.sid if isinstance(s, Symbol) else None
            out.append(fund.Fundamental(sec, sid) if sid is not None and sid in sec.pos else None)
        return out

    # -- Last daily bar --

    def last_bar(self, symbol: Symbol) -> dict | None:
        sid = symbol.id.sid
        if sid is None:
            return None
        c = self._day().setdefault("bars", {})
        if sid not in c:
            px = self.portal.prices([sid], ("open", "high", "low", "close", "volume"), bars=10, adjust="raw")
            px = px.dropna(subset=["close"])
            if px.empty:
                c[sid] = None
            else:
                r = px.iloc[-1]
                c[sid] = {"date": px.index[-1][1].date(), **{k: float(r[k]) for k in px.columns}}
        return c[sid]

    def prefetch_bars(self, sids) -> None:
        """Look up the last visible daily bar of these securities in one go and cache it (last_bar one by one is too slow: risk management looks at all holdings every day)."""
        c = self._day().setdefault("bars", {})
        need = sorted({int(s) for s in sids if s is not None and int(s) not in c})
        if not need:
            return
        px = self.portal.prices(need, ("open", "high", "low", "close", "volume"), bars=10, adjust="raw")
        px = px.dropna(subset=["close"])
        for sid in need:
            c[sid] = None
        if len(px):
            last = px.groupby(level="sid").tail(1)
            for (sid, d), r in last.iterrows():
                c[int(sid)] = {"date": d.date(), **{k: float(r[k]) for k in px.columns}}

    def bars_on(self, sids: list[int], day: date) -> pd.DataFrame:
        """The daily bars (raw prices) of these securities on day. day must already be visible."""
        if not sids:
            return pd.DataFrame()
        return self.portal.prices(sids, ("open", "high", "low", "close", "volume"), first=day, last=day,
                                  adjust="raw").dropna(subset=["close"])

    # -- Features table (platform extension) --

    def features(self, symbols=None, names=None, grid=None, only_universe: bool = True) -> pd.DataFrame:
        p = self.portal
        if grid is None:
            cands = {g: p.features(names=names, grid=g, only_universe=False) for g in ("M", "D")}
            dates = {g: (f["date"].iloc[0] if len(f) else None) for g, f in cands.items()}
            have = [g for g in ("M", "D") if dates[g] is not None]
            if not have:
                f = cands["M"]
            else:
                latest = max(dates[g] for g in have)
                tie = [g for g in have if dates[g] == latest]
                grid = ("D" if self.live_mode else "M") if len(tie) == 2 else tie[0]
                f = cands[grid]
            if only_universe and symbols is None and len(f):
                f = f[f["in_universe"].astype(bool)]
        else:
            f = p.features(names=names, grid=grid, only_universe=only_universe and symbols is None)
        if symbols is not None:
            if isinstance(symbols, Symbol | str):
                symbols = [symbols]
            want = [s.id.sid if isinstance(s, Symbol) else self.sid(s) for s in symbols]
            f = f[f.index.isin([w for w in want if w is not None])]
        f = f.copy()
        f.index = pd.Index([self.symbol_of(s) for s in f.index], name="symbol")
        return f

    # -- Log: implemented by subclasses --

    def log(self, level: str, message) -> None:
        print(f"{self.algo_time:%Y-%m-%d %H:%M:%S} [{level}] {message}")


def _aware(t: datetime) -> datetime:
    if isinstance(t, date) and not isinstance(t, datetime):
        t = datetime.combine(t, time(0, 0))
    return t.astimezone(NY) if t.tzinfo else t.replace(tzinfo=NY)
