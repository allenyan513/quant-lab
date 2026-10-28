"""Data and Context: how a strategy sees the world.

    data = Data()                                 # the store, loaded lazily, shared
    ctx = Context(data, "2026-09-30")             # the close of one session
    ctx.universe(min_mcap=10e9)                   # eligible companies at that month end
    ctx.latest("earnings", fields=["sue"], max_age_days=120)
    ctx.prices(sids, lookback=252)                # sessions x sids, up to as_of

Every method returns only rows with `known <= as_of` (schema.py). That
filter lives HERE, once, so no strategy has to remember it - and no strategy
can get around it: datasets marked visible=False (future returns, P6's
legacy flags) are refused even if the Data object can read them.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qf.calendar import Calendar
from qf.data import caps, schema, spikes
from qf.data.store import DataStore

# Which date "age" is measured from in latest(max_age_days=...): P10 counted
# an announcement's age from the announcement date.
AGE_FROM = {"earnings": "announced", "statements": "known"}


class Data:
    """The store's tables in memory, sorted by when each row became known.

    One Data is shared by every Context of a backtest, so each table is read
    once. `engine=True` also opens the simulator-only datasets; Contexts
    still refuse them."""

    def __init__(self, store: DataStore | None = None, *, engine: bool = False, universe: str = "qf",
                 tables: dict[str, pd.DataFrame] | None = None) -> None:
        """universe="p6" swaps in P6's own monthly values - its eligible flag
        (which looks one month ahead, design doc 10b) and its fundamentals
        and factors - only to reproduce P5-P12. universe="qf" leaves out the
        hand-checked wrong market caps (qf/data/caps.py, cap_reviews.csv) and
        blanks the daily closes judged bad prints (qf/data/spikes.py,
        price_reviews.csv)."""
        if universe not in ("qf", "p6"):
            raise ValueError(f"universe must be 'qf' or 'p6', not {universe!r}")
        self.store = store if store is not None else DataStore()
        self.engine = engine
        self.universe = universe
        self._tables: dict[str, pd.DataFrame] = {}
        self._known: dict[str, np.ndarray] = {}
        self._matrix: dict[str, pd.DataFrame] = {}
        self._snapshots: dict[int, pd.DataFrame] = {}
        self._calendar: Calendar | None = None
        for name, df in (tables or {}).items():
            self._put(name, df)

    def table(self, name: str) -> pd.DataFrame:
        spec = schema.get(name)
        if not spec.visible and not self.engine:
            raise PermissionError(f"{name!r} is for the simulator only (schema.py)")
        if name not in self._tables:
            df = self.store.read(name)
            if name == "monthly" and self.universe == "p6":
                legacy = self.store.read("p6_legacy")
                swap = [c for c in legacy.columns if c in df.columns and c not in ("sid", "month", "month_end")]
                df = df.drop(columns=swap).merge(legacy[["sid", "month", *swap]], on=["sid", "month"], how="left")
                df["eligible"] = df["eligible"].fillna(False).astype(bool)
            elif name == "monthly":
                df = df.assign(eligible=df["eligible"].fillna(False).astype(bool) & ~caps.is_bad(df))
            elif name == "prices_daily" and self.universe == "qf":
                df = spikes.clean(df)                 # bad prints a person judged wrong (spikes.py)
            self._put(name, df)
        return self._tables[name]

    def known(self, name: str) -> np.ndarray:
        self.table(name)
        return self._known[name]

    @property
    def calendar(self) -> Calendar:
        if self._calendar is None:
            self._calendar = Calendar(self.table("calendar")["date"])
        return self._calendar

    def matrix(self, field: str) -> pd.DataFrame:
        """prices_daily[field] as sessions x sids (built once).
        "dollar_volume" = adj_close x volume."""
        if field not in self._matrix:
            p = self.table("prices_daily")
            if field == "dollar_volume":
                p = p[["date", "sid"]].assign(dollar_volume=p["adj_close"] * p["volume"])
            self._matrix[field] = p.pivot(index="date", columns="sid", values=field).sort_index()
        return self._matrix[field]

    def snapshot(self, as_of) -> pd.DataFrame:
        """The latest month-end rows of `monthly` known at as_of, by sid
        (shared by every Context: a daily schedule asks ~21 times a month)."""
        known = self.known("monthly")
        n = int(np.searchsorted(known, np.datetime64(pd.Timestamp(as_of), "ns"), "right"))
        if n not in self._snapshots:
            m = self.table("monthly")
            lo = int(np.searchsorted(known, known[n - 1], "left")) if n else 0
            self._snapshots[n] = m.iloc[lo:n].set_index("sid")
        return self._snapshots[n]

    def replace(self, **tables: pd.DataFrame) -> "Data":
        """A copy with some tables swapped (tests: change the future, see
        that nothing in the past moves)."""
        out = Data(self.store, engine=self.engine, universe=self.universe)
        for name in self._tables:
            out._put(name, self._tables[name])
        for name, df in tables.items():
            out._put(name, df)
        return out

    def _put(self, name: str, df: pd.DataFrame) -> None:
        spec = schema.get(name)
        if spec.known:
            df = df.sort_values([spec.known, *spec.key], kind="stable").reset_index(drop=True)
            self._known[name] = df[spec.known].to_numpy(dtype="datetime64[ns]")
        self._tables[name] = df
        self._matrix = {} if name == "prices_daily" else self._matrix
        self._snapshots = {} if name == "monthly" else self._snapshots


class Context:
    """What can be known at the close of session `as_of`."""

    def __init__(self, data: Data, as_of, portfolio: pd.Series | None = None) -> None:
        self.data = data
        self.as_of = pd.Timestamp(as_of).normalize()
        if not data.calendar.is_session(self.as_of):
            raise ValueError(f"{self.as_of:%Y-%m-%d} is not a session")
        self.portfolio = portfolio if portfolio is not None else pd.Series(dtype=float)
        self._cache: dict[str, pd.DataFrame] = {}

    # -- the one filter -------------------------------------------------------
    def visible(self, name: str) -> pd.DataFrame:
        """Every row of `name` known at as_of (known <= as_of)."""
        spec = schema.get(name)
        if not spec.visible:
            raise PermissionError(f"{name!r} is for the simulator only (schema.py)")
        if name not in self._cache:
            df = self.data.table(name)
            if spec.known:
                n = np.searchsorted(self.data.known(name), np.datetime64(self.as_of, "ns"), "right")
                df = df.iloc[:n]
            self._cache[name] = df
        return self._cache[name]

    # -- the month-end snapshot ----------------------------------------------
    def monthly(self, fields: list[str] | None = None, sids=None) -> pd.DataFrame:
        """The latest month-end snapshot known at as_of (one row per company
        in it). A company missing from that month - it stopped trading - is
        missing here too, not carried forward."""
        snap = self.data.snapshot(self.as_of)          # shared: hand out copies only
        if sids is not None:
            snap = snap.reindex(pd.Index(sids))
        elif fields is None:
            snap = snap.copy()
        return snap if fields is None else snap[fields]

    def universe(self, min_mcap: float | None = None, sectors=None, eligible: bool = True) -> pd.Index:
        snap = self.monthly(["eligible", "mcap", "sector"])
        keep = pd.Series(True, index=snap.index)
        if eligible:
            keep &= snap["eligible"].fillna(False).astype(bool)
        if min_mcap is not None:
            keep &= snap["mcap"] >= min_mcap
        if sectors is not None:
            keep &= snap["sector"].isin(list(sectors))
        return snap.index[keep.to_numpy()]

    def mcap(self, sids) -> pd.Series:
        return self.monthly(["mcap"], sids)["mcap"]

    def sector(self, sids) -> pd.Series:
        return self.monthly(["sector"], sids)["sector"]

    # -- daily prices ---------------------------------------------------------
    def prices(self, sids=None, field: str = "adj_close", lookback: int | None = 252) -> pd.DataFrame:
        """sessions x sids, the last `lookback` sessions up to as_of."""
        mat = self.data.matrix(field)
        n = np.searchsorted(mat.index.to_numpy(), np.datetime64(self.as_of, "ns"), "right")
        lo = 0 if lookback is None else max(0, n - lookback)
        out = mat.iloc[lo:n]
        return out if sids is None else out.reindex(columns=pd.Index(sids))

    def returns(self, sids=None, lookback: int | None = 252) -> pd.DataFrame:
        return self.prices(sids, field="ret", lookback=lookback)

    # -- events and statements -----------------------------------------------
    def latest(self, name: str, sids=None, fields: list[str] | None = None,
               max_age_days: int | None = None) -> pd.DataFrame:
        """Each company's most recent row known at as_of. max_age_days: drop
        rows older than that (age from AGE_FROM, default the known session)."""
        v = self.visible(name)
        if sids is not None:
            v = v[v["sid"].isin(pd.Index(sids))]
        last = v.drop_duplicates("sid", keep="last").set_index("sid")
        if max_age_days is not None:
            age = (self.as_of - pd.to_datetime(last[AGE_FROM.get(name, schema.get(name).known)])).dt.days
            last = last[age <= max_age_days]
        if sids is not None:
            last = last.reindex(pd.Index(sids))
        return last if fields is None else last[fields]

    def history(self, name: str, sids=None, fields: list[str] | None = None, start=None) -> pd.DataFrame:
        """All rows known at as_of (optionally known on/after `start`)."""
        v = self.visible(name)
        spec = schema.get(name)
        if start is not None and spec.known:
            v = v[v[spec.known] >= pd.Timestamp(start)]
        if sids is not None:
            v = v[v["sid"].isin(pd.Index(sids))]
        return v if fields is None else v[["sid", *[f for f in fields if f != "sid"]]]
