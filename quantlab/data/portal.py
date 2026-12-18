"""Point-in-time reads: the only entry point for reading core and features layer data; it also reads tables you put in
data/mine/ yourself (mine(), quantlab/data/mine.py).

A DataPortal carries a "now" (as_of, US Eastern time). Every row it returns satisfies known_date <= visible_through,
that is, "already knowable at the time asked". Features, models and algorithms all get data through it, so they cannot
see the future even if they try.

Apart from the writers (ingestion and updates in quantlab/data/), Store's own tests and test fixtures (quantlab/testing/),
no code uses Store.read directly; the one exception is quantlab/research/ff.py, which reads ff_factors (visible=False, so
DataPortal refuses it on purpose: research and evaluation only).
Evaluation that needs to see the future uses DataPortal(store, as_of=None), only in quantlab/research/. Elsewhere an
as_of=None portal is only the base that .at(day) portals are made from, or answers calendar/latest-day lookups; it is never
handed to feature, model or algorithm code.

Conventions:
- Dates in arguments accept datetime.date; date columns in returned tables are datetime64[ns].
- sids=None means all securities.
- Values a reviewer judged "wrong" (the `wrong_values` table, copied from reviews.csv by the daily update) are blank
  in every price and market-cap read: prices become NaN, the market cap falls back to the day before. A dividend judged
  wrong (or left out as suspect, quantlab/data/settle.py) is not there at all: not in table("dividends"), not in
  rows_on (so the broker doesn't pay it), not in the total-return adjustment.
"""
import bisect
from collections.abc import Sequence
from datetime import date, datetime, time
from typing import Literal

import numpy as np
import pandas as pd

from quantlab.core import NY
from quantlab.core.errors import NotVisible
from quantlab.data.schemas import FEATURE_BASE, STATEMENT_ITEMS, TABLES

from . import calendar as cal
from . import mine as mine_mod
from .quality import StoreReviews
from .store import Store

CLOSE, HALF_DAY_CLOSE = time(16, 0), time(13, 0)
CAP_MAX_AGE_DAYS = 10          # market_cap() takes the latest row; anything older than this does not count


class _Shared:
    """Cache that does not depend on the clock. Shared between objects obtained from at()."""

    def __init__(self, store: Store):
        c = store.read("calendar", where="true order by date")
        self.calendar: list[date] = [d.date() for d in c["date"]]
        self.half_days: set[date] = {d.date() for d in c.loc[c["is_half_day"].astype(bool), "date"]}
        self.events: pd.DataFrame | None = None           # multipliers of all corporate actions, see _events()
        # tables in data/mine/: name -> (file modification time, contents)
        self.mine: dict[str, tuple[float, pd.DataFrame]] = {}
        # values a reviewer judged "wrong"; fixed for the data version (quality.wrong_values)
        self.reviews = StoreReviews(store.read("wrong_values")) if store.has("wrong_values") else None
        # one year of the features table: ((year, grid, only_universe), every row of it), read once; each call still
        # cuts it by date and known_date (DataPortal._features_on)
        self.features_year: tuple[tuple, pd.DataFrame] | None = None
        # the broker's one-day reads (DataPortal.prices_on / rows_on): (table, year) -> (sids read so far, None = all;
        # every row of that year for them, no known_date cut). Each call still cuts by date and known_date.
        self.year_rows: dict[tuple[str, int], tuple[set[int] | None, pd.DataFrame]] = {}
        # treasury_daily, read once (about 5,000 rows for 20 years); treasury_yield cuts it by known_date
        self.treasury: pd.DataFrame | None = None


class DataPortal:
    def __init__(self, store: Store, as_of: datetime | date | None = None, reviews=None, _shared: _Shared | None = None):
        """as_of: what time it is now (US Eastern).
        - datetime: that moment. Before the close (16:00, 13:00 on half days), that day's data is not visible. Without a
          timezone it counts as Eastern.
        - date: 00:00 of that day (before the open), so that day's data is not visible.
        - None: after the close of the last day of data, everything is visible (for research).
        reviews: manual review verdicts; values judged "wrong" are dropped when reading market cap and prices.
        Default: the verdicts in the data version (the wrong_values table), so every read leaves them out."""
        self.store = store
        self._shared = _shared or _Shared(store)
        self.reviews = reviews if reviews is not None else self._shared.reviews
        days = self._shared.calendar
        if as_of is None:
            self.as_of = datetime.combine(days[-1] if days else date.min, time(23, 59), NY)
        elif isinstance(as_of, datetime):
            self.as_of = as_of.astimezone(NY) if as_of.tzinfo else as_of.replace(tzinfo=NY)
        else:
            self.as_of = datetime.combine(as_of, time(0, 0), NY)
        today = self.as_of.date()
        i = bisect.bisect_right(days, today) - 1          # the latest trading day on or before today
        if i >= 0 and days[i] == today:
            closes = HALF_DAY_CLOSE if today in self._shared.half_days else CLOSE
            if self.as_of.time() < closes:
                # today is a trading day but has not closed: today is not visible
                i -= 1
        self.visible_through: date = days[i] if i >= 0 else date.min

    def at(self, as_of) -> "DataPortal":
        """Switch to another moment, sharing the cache underneath. Behaves exactly like constructing a new one."""
        return DataPortal(self.store, as_of, self.reviews, _shared=self._shared)

    # -- Calendar --

    def sessions(self, first: date | None = None, last: date | None = None) -> list[date]:
        """Visible trading days, ascending. Only up to visible_through."""
        days = self._shared.calendar
        hi = bisect.bisect_right(days, min(last, self.visible_through) if last else self.visible_through)
        lo = bisect.bisect_left(days, first) if first else 0
        return days[lo:hi]

    def session_offset(self, d: date, n: int) -> date:
        """n > 0: the n-th trading day after d (excluding d). n < 0: the |n|-th trading day before d (excluding d). n =
        0: d itself.
        Within the data's calendar range it uses the trading days in the data; beyond it (the future) it uses the NYSE
        calendar."""
        if n == 0:
            return d
        days = self._shared.calendar
        if n > 0:
            i = bisect.bisect_right(days, d) + n - 1
            if days and i < len(days):
                return days[i]
            out, left = (days[-1], i - len(days) + 1) if days and d <= days[-1] else (d, n)
            for _ in range(left):
                out = cal.next_session(out)
            return out
        i = bisect.bisect_left(days, d) + n
        if days and i >= 0 and d <= cal.next_session(days[-1]):
            return days[i]
        out = d
        for _ in range(-n):
            out = cal.prev_session(out)
        return out

    # -- Securities --

    def securities(self) -> pd.DataFrame:
        """Visible securities, indexed by sid. Besides the securities columns, it carries the codes in effect at the
        time, symbol_fmp and symbol_pub."""
        vt = self.visible_through
        return self.store.sql("""
            select s.*, y.symbol_fmp, y.symbol_pub
            from securities s
            left join (
                select sid, symbol_fmp, symbol_pub,
                       row_number() over (partition by sid order by start_date desc) as rn
                from symbols where known_date <= ? and start_date <= ?
            ) y on y.sid = s.sid and y.rn = 1
            where s.known_date <= ?
            order by s.sid""", [vt, vt, vt]).set_index("sid")

    def symbols(self, sids: Sequence[int] | None = None, kind: Literal["pub", "fmp"] = "pub") -> pd.Series:
        """sid -> the code at the time."""
        s = self.securities()[f"symbol_{kind}"]
        return s if sids is None else s.reindex(pd.Index(list(sids), name="sid"))

    def sids(self, symbols: Sequence[str], kind: Literal["pub", "fmp"] = "pub") -> pd.Series:
        """code -> sid, looked up by the code in effect at the time. Codes not found are not in the result."""
        col = f"symbol_{kind}"
        s = self.securities().reset_index()
        s = s[s[col].isin(list(symbols))]
        alive = s["last_date"].isna() | (s["last_date"] >= pd.Timestamp(self.visible_through))
        s = s.assign(_alive=alive).sort_values(["_alive", "sid"], ascending=[False, True]).drop_duplicates(col)
        return pd.Series(s["sid"].to_numpy(), index=pd.Index(s[col], name="symbol"), name="sid").astype("int32")

    # -- Prices --

    def prices(self, sids: Sequence[int] | None = None, fields: Sequence[str] = ("close",),
               first: date | None = None, last: date | None = None, bars: int | None = None,
               adjust: Literal["raw", "split", "total"] = "total") -> pd.DataFrame:
        """Long table: row index (sid, date), columns are fields (some of open, high, low, close, volume).
        first/last give the date range; bars gives "the most recent N trading days up to last". last defaults to
        visible_through.
        adjust: raw = raw prices; split = adjust for splits only; total = adjust for splits and dividends (use this to
        compute returns).
        Adjustment only uses corporate actions up to visible_through, and the factor on visible_through is 1.
        With split and total, volume is adjusted inversely for splits, so "price x volume" is not affected by splits."""
        if adjust not in ("raw", "split", "total"):
            raise ValueError(f"adjust={adjust!r}: must be raw, split or total")
        vt = self.visible_through
        last = min(last, vt) if last else vt
        if bars is not None:
            first = self.session_offset(last, -(bars - 1)) if bars > 1 else last
        where, args = ["date <= ?", "known_date <= ?"], [last, vt]
        if first:
            where.append("date >= ?")
            args.append(first)
        if sids is not None:
            where.append("sid in (select unnest(?::integer[]))")
            args.append([int(s) for s in sids])
        need = list(dict.fromkeys(["sid", "date", *fields]))
        px = self.store.read("prices_daily", need, " and ".join(where) + " order by sid, date", args)
        if self.reviews is not None and len(px):
            px = _blank(px, self.reviews.verdicts("price"), [c for c in ("open", "high", "low", "close") if c in px])
        if adjust != "raw" and len(px):
            px = self._adjust(px, adjust)
        return px.set_index(["sid", "date"])[list(fields)]

    def prices_on(self, sids: Sequence[int], day: date, fields: Sequence[str] = ("close",)) -> pd.DataFrame:
        """The same rows as prices(sids, fields, first=day, last=day, adjust="raw"), read from a year kept in memory.
        For the broker simulation, which asks for one day of its holdings at every open and close: one query each was
        most of a long backtest (2026-12-14: 2 ETFs over 19 years, 14,500 queries, 23 s of 29 s). Each security's year
        is read once; the cut by date and known_date is made here on every call, so nothing unknown at "now" comes out."""
        need = list(dict.fromkeys(["sid", "date", *fields]))
        if not len(sids) or day > self.visible_through:
            return TABLES["prices_daily"].empty()[need].set_index(["sid", "date"])[list(fields)]
        rows = self._year("prices_daily", day.year, [int(s) for s in sids])
        px = self._on(rows, "date", day, sids)[need].copy()
        if self.reviews is not None and len(px):
            px = _blank(px, self.reviews.verdicts("price"), [c for c in ("open", "high", "low", "close") if c in px])
        return px.set_index(["sid", "date"])[list(fields)]

    def rows_on(self, name: str, day: date, sids: Sequence[int], columns: Sequence[str]) -> pd.DataFrame:
        """The same rows as table(name, columns, "<its date column> = day and sid in sids"), read from a year kept in
        memory (see prices_on). For the broker's splits and dividends of the day."""
        spec = TABLES[name]
        if not spec.visible:
            raise NotVisible(f"{name} is only for evaluation and simulation, it cannot be read through DataPortal")
        rows = self._on(self._year(name, day.year, None), spec.date_col, day, sids)
        if name == "dividends":
            rows = self._without_wrong_dividends(rows)
        return rows[list(columns)].reset_index(drop=True)

    def treasury_yield(self, maturity: str = "month1", on: date | None = None) -> float | None:
        """The latest Treasury yield of this maturity known by visible_through (or by `on`, if earlier), as a fraction a year
        (0.0373 = 3.73%); None when there is none (no treasury_daily table, or no row that early). For the broker's interest
        on cash: the engine asks its base portal with on=day, so the nightly lookup makes no new portal."""
        sh = self._shared
        if sh.treasury is None:
            sh.treasury = (self.store.read("treasury_daily", where="true order by known_date, date")
                           if self.store.has("treasury_daily") else pd.DataFrame(columns=TABLES["treasury_daily"].columns))
        t = sh.treasury
        through = min(on, self.visible_through) if on else self.visible_through
        if t.empty or maturity not in t or through == date.min:
            return None
        known = t.iloc[:t["known_date"].searchsorted(pd.Timestamp(through), "right")][maturity].dropna()
        return float(known.iloc[-1]) if len(known) else None

    def _without_wrong_dividends(self, rows: pd.DataFrame) -> pd.DataFrame:
        """rows of the dividends table (with sid, ex_date) without those judged wrong."""
        if self.reviews is None or rows.empty:
            return rows
        hit = _judged_wrong(rows[["sid", "ex_date"]].rename(columns={"ex_date": "date"}), self.reviews.verdicts("dividend"))
        return rows[~hit] if hit.any() else rows

    def _year(self, table: str, year: int, sids: list[int] | None) -> pd.DataFrame:
        """Every row of `table` dated in `year`, of these securities (None = all), ordered by (date, sid), with no
        known_date cut: only prices_on / rows_on read it, and they cut it. Securities not read yet are added in one
        query; years more than one before `year` are dropped (a backtest moves forward; the previous year serves the
        previous close on the first day of a year)."""
        cache = self._shared.year_rows
        have, rows = cache.get((table, year), (set(), None))
        if rows is not None and have is None:            # every security of the year is here already
            return rows
        if sids is None:
            missing, have, rows = None, set(), None      # read the whole year
        else:
            missing = sorted(set(sids) - have)
            if rows is not None and not missing:
                return rows
        spec = TABLES[table]
        col = spec.date_col
        where, args = [f"{col} >= ? and {col} <= ?"], [date(year, 1, 1), date(year, 12, 31)]
        if missing is not None:
            where.append("sid in (select unnest(?::integer[]))")
            args.append(missing)
        got = self.store.read(table, None, " and ".join(where) + f" order by {col}, sid", args,
                              partitions=[str(year)] if spec.by_year else None)
        if rows is not None and len(got):
            got = pd.concat([rows, got]).sort_values([col, "sid"], kind="stable").reset_index(drop=True)
        elif rows is not None:
            got = rows
        for key in [k for k in cache if k[0] == table and k[1] < year - 1]:
            del cache[key]
        cache[(table, year)] = (None if missing is None else have | set(missing), got)
        return got

    def _on(self, rows: pd.DataFrame, col: str, day: date, sids: Sequence[int]) -> pd.DataFrame:
        """The rows of `day` (rows ordered by col) of these securities known by visible_through."""
        t = pd.Timestamp(day)
        out = rows.iloc[rows[col].searchsorted(t, "left"):rows[col].searchsorted(t, "right")]
        gate = "known_date" if "known_date" in out.columns else col
        out = out[(out[gate] <= pd.Timestamp(self.visible_through)).to_numpy() & out["sid"].isin([int(s) for s in sids]).to_numpy()]
        return out

    def price_matrix(self, field: str = "close", first: date | None = None, last: date | None = None,
                     adjust: Literal["raw", "split", "total"] = "total") -> pd.DataFrame:
        """Wide table: rows are date (ascending), columns are sid."""
        long = self.prices(None, (field,), first, last, adjust=adjust)[field]
        return long.unstack("sid").sort_index()

    def _adjust(self, px: pd.DataFrame, adjust: str) -> pd.DataFrame:
        col = "total" if adjust == "total" else "split"
        ev = self._events()
        if ev.empty:
            return px
        px = px.sort_values("date", kind="stable")
        ahead = pd.merge_asof(px[["sid", "date"]], ev, on="date", by="sid", direction="forward",
                              # for each row: the "product of all later events" carried by the nearest event after it
                              allow_exact_matches=False)
        vt = pd.DataFrame({"sid": px["sid"].unique().astype("int32")})
        vt["date"] = np.datetime64(self.visible_through, "ns")
        vt = pd.merge_asof(vt, ev, on="date", by="sid", direction="forward",
                           allow_exact_matches=False).set_index("sid")
        # only use events up to visible_through = "product of all later events" / "product of events after
        # visible_through"
        beyond = px["sid"].map(vt[col]).fillna(1.0).to_numpy()
        beyond_split = px["sid"].map(vt["split"]).fillna(1.0).to_numpy()
        factor = ahead[col].fillna(1.0).to_numpy() / beyond
        split_factor = ahead["split"].fillna(1.0).to_numpy() / beyond_split
        for c in ("open", "high", "low", "close"):
            if c in px:
                px[c] = px[c].to_numpy() * factor
        if "volume" in px:
            px["volume"] = px["volume"].to_numpy() / split_factor
        return px.sort_values(["sid", "date"], kind="stable")

    def _events(self) -> pd.DataFrame:
        """All corporate actions, one row per (sid, date), carrying "the product of the multipliers of all events from
        this day (inclusive) on": columns total, split.
        Split multiplier = 1 / ratio. Dividend multiplier = 1 - amount / raw close of the trading day before the
        ex-date; a dividend in the wrong_values table (judged wrong, or left out as suspect) has none.
        The multipliers are fixed when the event happens and do not depend on the clock, so the whole Store computes
        them only once."""
        if self._shared.events is None:
            ev = self.store.sql("""
                with d as (
                    select d.sid, d.ex_date as date, 1 - d.amount / p.close as mult, 1.0 as split_mult
                    from dividends d asof join prices_daily p on d.sid = p.sid and d.ex_date > p.date
                    where not exists (select 1 from wrong_values w
                                      where w.kind = 'dividend' and w.sid = d.sid and w.date = d.ex_date)
                ), s as (
                    select sid, date, 1 / ratio as mult, 1 / ratio as split_mult from splits where ratio > 0
                )
                select sid, date, product(mult) as mult, product(split_mult) as split_mult
                from (select * from d union all select * from s)
                where mult > 0 and mult is not null
                group by sid, date order by sid, date""")
            if len(ev):
                back = ev.iloc[::-1]
                ev["total"] = back.groupby("sid")["mult"].cumprod().iloc[::-1]
                ev["split"] = back.groupby("sid")["split_mult"].cumprod().iloc[::-1]
                ev = ev[["sid", "date", "total", "split"]].astype({"sid": "int32"}).sort_values("date", kind="stable")
            else:
                ev = pd.DataFrame({"sid": pd.Series(dtype="int32"), "date": pd.Series(dtype="datetime64[ns]"),
                                   "total": pd.Series(dtype="float64"), "split": pd.Series(dtype="float64")})
            self._shared.events = ev.reset_index(drop=True)
        return self._shared.events

    def market_cap(self, sids: Sequence[int] | None = None, on: date | None = None) -> pd.DataFrame:
        """For each security, the market cap row on or before on, the latest one (looking back at most 10 days). on
        defaults to visible_through.
        Row index sid, columns market_cap, shares, date."""
        vt = self.visible_through
        on = min(on, vt) if on else vt
        args = [on, on, CAP_MAX_AGE_DAYS, vt]
        only = ""
        if sids is not None:
            only = "and sid in (select unnest(?::integer[]))"
            args.append([int(s) for s in sids])
        cap = self.store.sql(f"""
            select sid, date, market_cap, shares from market_cap
            where date <= ? and date >= ?::date - ?::integer and known_date <= ? {only}
            order by sid, date""", args)
        if self.reviews is not None and len(cap):
            cap = cap[~_judged_wrong(cap, self.reviews.verdicts("cap"))]
        return cap.drop_duplicates("sid", keep="last").set_index("sid")[["market_cap", "shares", "date"]]

    # -- Statements --

    def statements(self, sids: Sequence[int] | None = None, freq: Literal["Q", "A"] = "Q", last: int = 8,
                   columns: Sequence[str] | None = None) -> pd.DataFrame:
        """For each security the latest last reporting periods, taking the latest visible version of each period.
        Long table, sorted by (sid, q). Columns: sid, period_end, q (0 = latest period, 1 = the one before...), version,
        fiscal_year,
        fiscal_period, known_date, accepted_at, known_imputed, plus the line items given by columns (default all)."""
        items = list(columns) if columns is not None else STATEMENT_ITEMS
        cols = ", ".join(f'"{c}"' for c in ["sid", "period_end", "version", "fiscal_year", "fiscal_period",
                                            "known_date", "accepted_at", "known_imputed", *items])
        args = [freq, self.visible_through]
        only = ""
        if sids is not None:
            only = "and sid in (select unnest(?::integer[]))"
            args.append([int(s) for s in sids])
        args.append(last)
        return self.store.sql(f"""
            with visible as (
                select *, row_number() over (partition by sid, period_end order by version desc) as rn
                from statements where freq = ? and known_date <= ? {only}
            ), ranked as (
                select {cols}, (row_number() over (partition by sid order by period_end desc) - 1)::integer as q
                from visible where rn = 1
            )
            select * from ranked where q < ? order by sid, q""", args)

    def earnings(self, sids: Sequence[int] | None = None, first: date | None = None,
                 last: date | None = None) -> pd.DataFrame:
        """Visible earnings announcements, sorted by (sid, announce_date). first/last apply to the announcement date."""
        return self._events_table("earnings", "announce_date", sids, first, last)

    def ratings(self, sids: Sequence[int] | None = None, first: date | None = None,
                last: date | None = None) -> pd.DataFrame:
        """Visible analyst rating changes, sorted by (sid, date)."""
        return self._events_table("ratings", "date", sids, first, last)

    def estimates(self, sids: Sequence[int] | None = None, on: date | None = None) -> pd.DataFrame:
        """The latest analyst estimates visible on on: for each (sid, freq, period_end) take the row with the latest
        fetch date. on defaults to visible_through."""
        vt = self.visible_through
        on = min(on, vt) if on else vt
        args = [on, vt]
        only = ""
        if sids is not None:
            only = "and sid in (select unnest(?::integer[]))"
            args.append([int(s) for s in sids])
        return self.store.sql(f"""
            select * exclude (rn) from (
                select *, row_number() over (partition by sid, freq, period_end order by date desc) as rn
                from estimates where date <= ? and known_date <= ? {only}
            ) where rn = 1 order by sid, freq, period_end""", args)

    def sectors(self, sids: Sequence[int] | None = None) -> pd.DataFrame:
        """Each security's sector at the time (the latest visible row). Row index sid, columns sector, industry,
        date."""
        args = [self.visible_through]
        only = ""
        if sids is not None:
            only = "and sid in (select unnest(?::integer[]))"
            args.append([int(s) for s in sids])
        return self.store.sql(f"""
            select sid, sector, industry, date from (
                select *, row_number() over (partition by sid order by date desc) as rn
                from sectors where known_date <= ? {only}
            ) where rn = 1 order by sid""", args).set_index("sid")

    def _events_table(self, table, date_col, sids, first, last) -> pd.DataFrame:
        where, args = [], []
        if first:
            where.append(f"{date_col} >= ?")
            args.append(first)
        if last:
            where.append(f"{date_col} <= ?")
            args.append(last)
        if sids is not None:
            where.append("sid in (select unnest(?::integer[]))")
            args.append([int(s) for s in sids])
        return self.table(table, where=(" and ".join(where) or "true"), params=args,
                          order=f"sid, {date_col}")

    # -- Features table --

    def features(self, names: Sequence[str] | None = None, on: date | None = None,
                 grid: Literal["M", "D"] = "M", only_universe: bool = True) -> pd.DataFrame:
        """The features table for the rating day on, row index sid. on=None takes the latest visible rating day.
        names only limits which feature columns are returned; base columns (symbol, company_id, price, market_cap,
        adv_60d, universe_rank,
        in_universe, stmt_age_days, date, grid, known_date) are always returned. If that day is not in the table (or not
        visible yet): returns an empty table.
        A feature in names that the table does not have: KeyError."""
        vt = self.visible_through
        # search from the latest year backwards and stop when found: read only (with a master, download only) the year
        # that is used
        if on is None:
            # a rating day can be a year later than its known date (the row for the first rating day of January is
            # knowable at the end of December the year before), so start from the year after vt
            for year in sorted((p for p in self.store.partitions("features") if int(p) <= vt.year + 1), reverse=True):
                d = self.store.read("features", ["date"], "grid = ? and known_date <= ?", [grid, vt], partitions=[year])
                if not d.empty:
                    on = d["date"].max().date()
                    break
            if on is None:
                return TABLES["features"].empty().set_index("sid")
        f = self._features_on(on, grid, only_universe).set_index("sid")
        if names is not None:
            missing = [n for n in names if n not in f.columns]
            # a year with no data yet has only the schema's columns: nothing to check the names against
            if missing and str(on.year) in self.store.partitions("features"):
                raise KeyError(f"These features are not in the features table: {missing}")
            f = f.reindex(columns=[c for c in FEATURE_BASE if c != "sid"] + list(names))
        return f

    def _features_on(self, on: date, grid: str, only_universe: bool) -> pd.DataFrame:
        """The rows of rating day `on` known by visible_through, ordered by sid: the same rows as the query
        "date = on and grid and known_date <= visible_through [and in_universe] order by sid".
        The year's rows are read once and kept (one year at a time, ~200 MB for a year of the daily grid in the
        universe): a year file is one row group, so reading a single day decompressed all of it, ~0.13 s each trading
        day of a backtest (2026-12-08). The cut by known_date is made here on every call, so nothing unknown at "now"
        comes out."""
        key = (str(on.year), grid, only_universe)
        hit = self._shared.features_year
        if hit is None or hit[0] != key:
            where = "grid = ?" + (" and in_universe" if only_universe else "")
            rows = self.store.read("features", where=where + " order by date, sid", params=[grid], partitions=[key[0]])
            self._shared.features_year = hit = (key, rows)
        rows = hit[1]
        keep = (rows["date"] == pd.Timestamp(on)) & (rows["known_date"] <= pd.Timestamp(self.visible_through))
        return rows[keep.to_numpy()].reset_index(drop=True)

    # -- General --

    def mine(self, name: str, columns: Sequence[str] | None = None, sids: Sequence[int] | None = None) -> pd.DataFrame:
        """A table you put in data/mine/<name>.parquet yourself (quantlab/data/mine.py); returns only rows known at the
        time:
        if there is a known_date column it uses that, otherwise date (known after that day's close, like prices); both
        must be <= visible_through.
        columns: only these columns (date, sid, known_date are always included); sids: only these securities (the table
        needs a sid column).
        If the file has not changed the in-memory copy is used; if it changed it is re-read automatically."""
        p = mine_mod.path(name, self.store.root)
        if not p.is_file():
            have = [t["name"] for t in mine_mod.names(self.store.root)]
            raise FileNotFoundError(f"data/mine/ has no {name} (it has: {have or 'no tables yet'}). "
                                    "Write it first with quantlab.data.mine.save")
        stamp = p.stat().st_mtime
        hit = self._shared.mine.get(name)
        if hit is None or hit[0] != stamp:
            hit = (stamp, mine_mod.check(pd.read_parquet(p)))
            self._shared.mine[name] = hit
        df = hit[1]
        gate = df["known_date"] if "known_date" in df.columns else df["date"]
        out = df[gate <= pd.Timestamp(self.visible_through)]
        if sids is not None:
            if "sid" not in out.columns:
                raise KeyError(f"{name} has no sid column, so it cannot be read by security")
            out = out[out["sid"].isin([int(s) for s in sids])]
        if columns is not None:
            keep = [c for c in ("date", "sid", "known_date") if c in out.columns]
            out = out[list(dict.fromkeys([*keep, *columns]))]
        return out.reset_index(drop=True)

    def table(self, name: str, columns: Sequence[str] | None = None, where: str | None = None,
              params: Sequence | None = None, order: str | None = None) -> pd.DataFrame:
        """Read any table visible to algorithms, automatically adding known_date <= visible_through.
        Reading a table with visible=False (such as delistings) raises NotVisible. calendar has no known_date, so it
        filters by date."""
        if name not in TABLES:
            raise KeyError(f"No such table: {name}")
        spec = TABLES[name]
        if not spec.visible:
            raise NotVisible(f"{name} is only for evaluation and simulation, it cannot be read through DataPortal")
        gate = "known_date <= ?" if "known_date" in spec.columns else "date <= ?"
        cond = f"({where}) and {gate}" if where else gate
        if order:
            cond += f" order by {order}"
        wrong = name == "dividends" and self.reviews is not None and len(self.reviews.verdicts("dividend"))
        need = list(dict.fromkeys([*columns, "sid", "ex_date"])) if wrong and columns is not None else columns
        out = self.store.read(name, need, cond, [*(params or []), self.visible_through])
        if wrong:                                       # dividends judged wrong are not there at all
            out = self._without_wrong_dividends(out)
            out = (out if columns is None else out[list(columns)]).reset_index(drop=True)
        return out

    def delistings(self, sids: Sequence[int]) -> dict[int, date]:
        """sid -> last trading day, for those of these securities with a delisting record known by now.
        delistings is visible=False: only the brokerage simulation reads it (through engine.market_portal, to close out a
        holding that stopped trading); never features, models or algorithms."""
        if not sids or not self.store.has("delistings"):
            return {}
        d = self.store.read("delistings", ["sid", "last_date"], "sid in (select unnest(?::integer[])) and known_date <= ?",
                            [[int(s) for s in sids], self.visible_through])
        return {int(r.sid): r.last_date.date() for r in d.itertuples()}


def _blank(px: pd.DataFrame, verdicts: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Blank out prices that a human judged "wrong"."""
    if not cols:
        return px
    hit = _judged_wrong(px, verdicts)
    if hit.any():
        px.loc[hit, cols] = np.nan
    return px


def _judged_wrong(rows: pd.DataFrame, verdicts: pd.DataFrame) -> np.ndarray:
    """Which rows (columns sid, date) were judged "wrong". Only the few stocks with a verdict are matched by (sid, date),
    so a read of millions of rows stays cheap."""
    hit = np.zeros(len(rows), dtype=bool)
    wrong = verdicts[verdicts["verdict"] == "wrong"]
    if wrong.empty or rows.empty:
        return hit
    near = rows["sid"].isin(wrong["sid"].unique()).to_numpy()
    if near.any():
        bad = pd.MultiIndex.from_frame(wrong[["sid", "date"]].assign(date=pd.to_datetime(wrong["date"])))
        hit[near] = pd.MultiIndex.from_frame(rows.loc[near, ["sid", "date"]]).isin(bad)
    return hit
