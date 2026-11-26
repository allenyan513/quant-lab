"""算法运行时的"环境"：时钟、DataPortal、代码解析、横截面和最后一根日线的缓存、日志。

引擎（loop.Engine）和研究环境（quantbook.QuantBook）各有一个，算法只通过它取数据。
**算法拿不到 Store**：一切读取都经过 self.portal，而 self.portal 永远是 base.at(当前时刻)。

缓存都按"最后一个可见交易日"（visible_through）分：同一个可见日里，时刻变了数据也不变。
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

    def __init__(self, store: Store, now: datetime | None = None):
        self.store = store
        self.base = DataPortal(store)                 # as_of=None：全部可见。只用来派生 at()，不直接给算法
        self._now = self.base.as_of if now is None else _aware(now)
        self._portal: DataPortal | None = None
        self._day_cache: dict[date, dict] = {}
        self._symbols: dict[int, Symbol] = {}

    # —— 时钟 ——

    @property
    def now(self) -> datetime:
        return self._now

    @property
    def algo_time(self) -> datetime:
        """算法看到的时刻：美东，不带时区（和 QC 一样）。"""
        return self._now.replace(tzinfo=None)

    @property
    def utc_time(self) -> datetime:
        return self._now.astimezone(UTC).replace(tzinfo=None)

    def set_time(self, at: datetime) -> None:
        at = _aware(at)
        if at != self._now:
            self._now = at
            self._portal = None                       # 用到时才 at()：没有事件的时刻不碰数据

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
            self._day_cache = {vt: {}}                # 只留当前可见日的
            c = self._day_cache[vt]
        return c

    @property
    def data_last_day(self) -> date | None:
        days = self.base.sessions()
        return days[-1] if days else None

    # —— 代码 ——（symbol.Resolver）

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

    # —— 横截面和基本面对象 ——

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

    # —— 最后一根日线 ——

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
        """一次把这些证券最后一根可见日线查好放进缓存（last_bar 一只一只查太慢：风控每天看全部持仓）。"""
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
        """这些证券在 day 这天的日线（原始价）。day 必须已经可见。"""
        if not sids:
            return pd.DataFrame()
        return self.portal.prices(sids, ("open", "high", "low", "close", "volume"), first=day, last=day,
                                  adjust="raw").dropna(subset=["close"])

    # —— 因子表（平台的扩展）——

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

    # —— 日志：子类实现 ——

    def log(self, level: str, message) -> None:
        print(f"{self.algo_time:%Y-%m-%d %H:%M:%S} [{level}] {message}")


def _aware(t: datetime) -> datetime:
    if isinstance(t, date) and not isinstance(t, datetime):
        t = datetime.combine(t, time(0, 0))
    return t.astimezone(NY) if t.tzinfo else t.replace(tzinfo=NY)
