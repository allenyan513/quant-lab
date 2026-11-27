"""Table-reading interface: the shortest path for notebooks.

    from quantlab.research.read import read, open_store
    f = read("features", columns=["sid", "date", "roic"], first="2020-01-01")

For research, everything visible (DataPortal(store, as_of=None)). Tables only for evaluation (delistings) cannot be
read, same as DataPortal.
"""
from collections.abc import Sequence
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

_DEFAULT: dict[str, Store] = {}


def open_store(version: str | None = None) -> Store:
    """Open the data directory per Settings.data_root (version=None is the current version). The one without a version
    is cached, and read() uses it by default."""
    from quantlab.core.settings import load
    from quantlab.data import mirror
    settings = load()
    mirror.ensure_fresh(settings)          # when this machine's data directory is a copy of the bucket, align with the master copy first
    store = Store(settings.data_root, version)
    if version is None:
        _DEFAULT["store"] = store
    return store


def read(*args, columns: Sequence[str] | None = None, first: str | date | None = None,
         last: str | date | None = None, where: str | None = None, params: Sequence | None = None,
         store: Store | None = None) -> pd.DataFrame:
    """read("features", columns=[...], first="2020-01-01").
    To keep old notebooks mostly unchanged, the old form read(qb, "table name", ...) is also accepted: if the first
    argument is not a string it is ignored.
    first and last apply to the date column of this table (TableSpec.date_col), both inclusive. where/params are extra
    SQL conditions."""
    args = list(args)
    if args and not isinstance(args[0], str):
        args = args[1:]
    if len(args) != 1:
        raise TypeError("Usage: read(table, columns=…, first=…, last=…)")
    name = args[0]
    if name not in TABLES:
        raise KeyError(f"No table {name}; available: {sorted(TABLES)}")
    store = store or _DEFAULT.get("store") or open_store()
    col = TABLES[name].date_col
    conds, values = [], []
    if where:
        conds.append(f"({where})")
        values.extend(params or [])
    for op, v in ((">=", first), ("<=", last)):
        if v is None:
            continue
        if col is None:
            raise ValueError(f"{name} has no date column: first/last do not apply")
        conds.append(f"{col} {op} ?")
        values.append(pd.Timestamp(v).date())
    order = ", ".join(c for c in TABLES[name].key)
    return DataPortal(store, as_of=None).table(name, columns, where=" and ".join(conds) or None,
                                               params=values, order=order)
