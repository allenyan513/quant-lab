"""The various ways of calling history() -> table.

    history(symbols, 60, Resolution.DAILY)                 each security's own latest 60 daily bars with trades
    history(symbol, 60)                                    a single one; frequency defaults to daily
    history(symbols, start, end, Resolution.DAILY)         start and end time (a daily bar's end time falls in [start, end])
    history(symbols, timedelta(days=90), Resolution.DAILY) a time span (end time falls in (now - 90 days, now])
    history(..., data_normalization_mode=DataNormalizationMode.RAW)

Returns a pandas table: a two-level row index (symbol, time), symbol is a Symbol object, time is the end time of this daily bar (16:00 on the close day);
columns open, high, low, close, volume. Fully adjusted prices by default. With no data it returns an empty table and does not raise.
Data all comes from the DataPortal at the current time: no cross-day price matrix is cached here.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta

import pandas as pd

from quantlab.contracts.errors import NotSupported

from .symbol import Symbol, adjust_of, check_resolution

COLUMNS = ["open", "high", "low", "close", "volume"]
BAR_END = time(16, 0)


def empty() -> pd.DataFrame:
    idx = pd.MultiIndex.from_arrays([[], pd.DatetimeIndex([])], names=["symbol", "time"])
    return pd.DataFrame({c: pd.Series(dtype="float64") for c in COLUMNS}, index=idx)


def _symbols(ctx, arg) -> list[Symbol]:
    if isinstance(arg, Symbol | str):
        arg = [arg]
    if isinstance(arg, type):
        raise NotSupported(f"history({arg.__name__}, ...) (history by data type)", 2)
    out = []
    for s in arg:
        if isinstance(s, str):
            s = ctx.symbol(s)
        elif not isinstance(s, Symbol):
            s = getattr(s, "symbol", s)               # Security and Fundamental also work
            if not isinstance(s, Symbol):
                raise TypeError(f"the first argument of history must be a Symbol, a ticker, or a list of them, got {type(s).__name__}")
        out.append(s)
    return out


def _as_datetime(x) -> datetime:
    if isinstance(x, datetime):
        return x.replace(tzinfo=None) if x.tzinfo else x
    if isinstance(x, date):
        return datetime.combine(x, time(0, 0))
    if isinstance(x, pd.Timestamp):
        return x.to_pydatetime().replace(tzinfo=None)
    raise TypeError(f"history start and end must be a datetime or date, got {type(x).__name__}")


def history(ctx, *args, **kwargs) -> pd.DataFrame:
    if not args:
        raise TypeError("history needs at least one argument: the securities")
    symbols = _symbols(ctx, args[0])
    rest = list(args[1:])
    resolution = kwargs.pop("resolution", None)
    mode = kwargs.pop("data_normalization_mode", None)
    for k in ("fill_forward", "extended_market_hours", "data_mapping_mode", "contract_depth_offset",
              "flatten"):
        kwargs.pop(k, None)
    if kwargs:
        raise TypeError(f"history does not know these arguments: {sorted(kwargs)}")

    if not rest:
        raise TypeError("history needs a bar count, a time span, or a start and end")
    first = rest.pop(0)
    if isinstance(first, int) and not isinstance(first, bool):
        how, n = "bars", first
    elif isinstance(first, timedelta):
        how, span = "span", first
    elif isinstance(first, datetime | date | pd.Timestamp):
        if not rest or not isinstance(rest[0], datetime | date | pd.Timestamp):
            raise TypeError("history was given a start, so it also needs an end")
        how, lo, hi = "range", _as_datetime(first), _as_datetime(rest.pop(0))
    else:
        raise TypeError(f"the second argument of history must be a bar count, a timedelta or a start time, got {type(first).__name__}")
    if rest:
        resolution = rest.pop(0)
    if rest:
        mode = rest.pop(0)                             # QC positional arguments: fill_forward etc.; here only the adjustment mode is recognized
    check_resolution(resolution, "history")
    adjust = adjust_of(mode)

    by_sid = {s.id.sid: s for s in symbols if s.id.sid is not None}
    if not by_sid:
        return empty()
    portal = ctx.portal
    now = ctx.algo_time
    sids = list(by_sid)
    fields = tuple(COLUMNS)
    if how == "bars":
        if n <= 0:
            return empty()
        px = _last_bars(portal, sids, n, adjust)
    elif how == "span":
        lo_day = (now - span).date()
        px = portal.prices(sids, fields, first=lo_day, adjust=adjust)
        px = px[_end_times(px) > (now - span)]
    else:
        if hi < lo:
            return empty()
        px = portal.prices(sids, fields, first=lo.date(), last=hi.date(), adjust=adjust)
        ends = _end_times(px)
        px = px[(ends >= lo) & (ends <= hi)]
    px = px.dropna(subset=["close"])
    if px.empty:
        return empty()
    return _shape(px, by_sid)


def _end_times(px: pd.DataFrame) -> pd.Series:
    d = px.index.get_level_values("date")
    return pd.Series(d + pd.Timedelta(hours=BAR_END.hour), index=px.index)


def _last_bars(portal, sids: list[int], n: int, adjust: str) -> pd.DataFrame:
    """Each security's own latest n daily bars with trades. First take n trading days from the calendar; securities that fall short (halted, delisted, newly listed) fetch more further back,
    until there are enough or the first day of data is reached."""
    fields = tuple(COLUMNS)
    days = portal.sessions()
    if not days:
        return portal.prices(sids, fields, bars=n, adjust=adjust)
    window = n
    px = portal.prices(sids, fields, bars=window, adjust=adjust).dropna(subset=["close"])
    while window < len(days):
        counts = px.groupby(level="sid").size().reindex(sids, fill_value=0)
        short = [int(s) for s in counts.index[counts < n]]
        if not short:
            break
        window = min(window * 4, len(days))
        more = portal.prices(short, fields, bars=window, adjust=adjust).dropna(subset=["close"])
        px = pd.concat([px.drop(index=short, level="sid", errors="ignore"), more]).sort_index()
    return px.groupby(level="sid", group_keys=False).tail(n)


def _shape(px: pd.DataFrame, by_sid: dict[int, Symbol]) -> pd.DataFrame:
    sid = px.index.get_level_values("sid")
    day = px.index.get_level_values("date")
    syms = [by_sid[int(s)] for s in sid]
    idx = pd.MultiIndex.from_arrays([syms, day + pd.Timedelta(hours=BAR_END.hour)], names=["symbol", "time"])
    out = pd.DataFrame({c: px[c].to_numpy("float64") for c in COLUMNS}, index=idx)
    return out
