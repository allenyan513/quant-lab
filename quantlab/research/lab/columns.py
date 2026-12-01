"""Three sources of new columns.

A. Existing columns: columns of the features table (registered features, or base columns like market_cap). Already in the
panel.
B. Prototype columns: a function that gives every stock a number on each rating date, not yet written to the features
table.

       from quantlab.research.lab import column

       @column("rate_beta")
       def rate_beta(portal, on, sids):        # returns a Series indexed by sid
           ...

C. Market series: a function that gives one number per rating date, the same for all stocks (Treasury changes, the SPY
trend...).

       from quantlab.research.lab import market

       @market("spy_ret_3m")
       def spy_ret_3m(portal, on):              # returns one number
           ...

Point-in-time is guaranteed by the tool: the portal handed to the function for rating date D is DataPortal(store,
as_of=D) (00:00 of D) and only sees data up to the D-1 close,
the same rule as the features in the features table. It cannot read the store directly, and at() can only move backward,
not forward, so it cannot peek at the future.
Computed columns are cached by "data version + the function's source code"; if the function changes it is recomputed.
"""
import hashlib
import inspect
import runpy
from collections.abc import Callable
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

COLUMNS: dict[str, Callable] = {}       # prototype columns: name -> func(portal, on, sids) -> Series
MARKETS: dict[str, Callable] = {}       # market series: name -> func(portal, on) -> float


def column(name: str):
    """Register a prototype column. Registering the same name again overwrites it (when the function is edited and rerun
    in a notebook)."""
    def wrap(func):
        COLUMNS[name] = func
        return func
    return wrap


def market(name: str):
    """Register a market series."""
    def wrap(func):
        MARKETS[name] = func
        return func
    return wrap


def load_file(path: str | Path) -> tuple[list[str], list[str]]:
    """Execute a file that uses @column / @market, return (the prototype columns it registered, the market series it
    registered)."""
    before_c, before_m = dict(COLUMNS), dict(MARKETS)
    runpy.run_path(str(path), run_name="quantlab_lab_columns")
    cols = [n for n, f in COLUMNS.items() if before_c.get(n) is not f]
    mkts = [n for n, f in MARKETS.items() if before_m.get(n) is not f]
    if not cols and not mkts:
        raise ValueError(f"{path} registers nothing with @column or @market")
    return cols, mkts


def source_hash(func: Callable) -> str:
    try:
        src = inspect.getsource(func)
    except (OSError, TypeError):
        src = repr(func)
    return hashlib.sha1(src.encode()).hexdigest()[:12]


class FrozenPortal:
    """The DataPortal a prototype function gets: it cannot read the store directly; at() can only move to a time no
    later than now (looking back is fine, looking forward is not).
    Looking back is allowed because functions of the feature library (features.api.inputs, universe) call portal.at(rating
    date) internally."""

    def __init__(self, portal: DataPortal):
        object.__setattr__(self, "_p", portal)

    def at(self, as_of) -> "FrozenPortal":
        p = object.__getattribute__(self, "_p")
        later = p.at(as_of)
        if later.visible_through > p.visible_through:
            raise PermissionError(f"A prototype column function cannot see data after the grading day: it can see up to {p.visible_through}, "
                                  f"portal.at({as_of}) would see {later.visible_through}")
        return FrozenPortal(later)

    def __getattr__(self, name):
        if name == "store":
            raise AttributeError("A prototype column function cannot read the store directly (portal.store): the ablation tool fixes the point in time")
        return getattr(object.__getattribute__(self, "_p"), name)

    def __setattr__(self, name, value):
        raise AttributeError("A prototype column function cannot modify the portal")


def _cache_file(cache_dir: Path | None, kind: str, name: str, func: Callable, store: Store) -> Path | None:
    if cache_dir is None:
        return None
    return Path(cache_dir) / f"{kind}-{name}-{store.version}-{source_hash(func)}.parquet"


def compute_column(store: Store, name: str, panel: pd.DataFrame, cache_dir: Path | None = None) -> pd.Series:
    """Prototype column: call the function once per rating date in the panel. Returns a Series with the same index as
    the panel (float, empty when it cannot be computed)."""
    func = COLUMNS[name]
    path = _cache_file(cache_dir, "col", name, func, store)
    have = pd.read_parquet(path) if path is not None and path.exists() else pd.DataFrame(columns=["date", "sid", "value"])
    done = set(pd.to_datetime(have["date"]).dt.date) if len(have) else set()
    base = DataPortal(store, as_of=None)
    parts = [have] if len(have) else []
    for day, rows in panel.groupby("date", sort=True):
        on = pd.Timestamp(day).date()
        if on in done:
            continue
        sids = rows["sid"].astype(int).tolist()
        v = func(FrozenPortal(base.at(on)), on, sids)
        v = pd.Series(v, dtype="float64").reindex(sids).replace([np.inf, -np.inf], np.nan)
        parts.append(pd.DataFrame({"date": pd.Timestamp(on), "sid": sids, "value": v.to_numpy()}))
    out = pd.concat(parts, ignore_index=True) if parts else have
    out["date"] = pd.to_datetime(out["date"])
    out["sid"] = out["sid"].astype("int64")
    if path is not None and len(out) > len(have):
        path.parent.mkdir(parents=True, exist_ok=True)
        out.to_parquet(path, index=False)
    key = pd.MultiIndex.from_arrays([pd.to_datetime(panel["date"]), panel["sid"].astype("int64")])
    return pd.Series(out.set_index(["date", "sid"])["value"].reindex(key).to_numpy(), index=panel.index, name=name)


def compute_market(store: Store, name: str, panel: pd.DataFrame, cache_dir: Path | None = None) -> pd.Series:
    """Market series: call the function once per rating date and spread the result over every row of that day. Returns a
    Series with the same index as the panel."""
    func = MARKETS[name]
    path = _cache_file(cache_dir, "mkt", name, func, store)
    have = pd.read_parquet(path) if path is not None and path.exists() else pd.DataFrame(columns=["date", "value"])
    values = dict(zip(pd.to_datetime(have["date"]), have["value"], strict=True)) if len(have) else {}
    base = DataPortal(store, as_of=None)
    new = False
    for day in sorted(pd.to_datetime(panel["date"].unique())):
        if day in values:
            continue
        v = func(FrozenPortal(base.at(day.date())), day.date())
        values[day] = float(v) if v is not None and np.isfinite(v) else np.nan
        new = True
    if path is not None and new:
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.DataFrame({"date": list(values), "value": list(values.values())}).to_parquet(path, index=False)
    return pd.to_datetime(panel["date"]).map(values).astype("float64").rename(name)
