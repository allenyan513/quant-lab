"""读表接口：给 notebook 用的最短路径。

    from quantlab.research.read import read, open_store
    f = read("features", columns=["sid", "date", "roic"], first="2020-01-01")

研究用，全部可见（DataPortal(store, as_of=None)）。只给评估用的表（delistings）读不到，和 DataPortal 一样。
"""
from collections.abc import Sequence
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

_DEFAULT: dict[str, Store] = {}


def open_store(version: str | None = None) -> Store:
    """按 Settings.data_root 打开数据目录（version=None 是当前版本）。不带版本的那个会缓存起来，read() 默认用它。"""
    from quantlab.core.settings import load
    from quantlab.data import mirror
    settings = load()
    mirror.ensure_fresh(settings)          # 本机的数据目录是桶的副本时，先和正本对齐
    store = Store(settings.data_root, version)
    if version is None:
        _DEFAULT["store"] = store
    return store


def read(*args, columns: Sequence[str] | None = None, first: str | date | None = None,
         last: str | date | None = None, where: str | None = None, params: Sequence | None = None,
         store: Store | None = None) -> pd.DataFrame:
    """read("features", columns=[...], first="2020-01-01")。
    为了让旧 notebook 少改，也接受旧的写法 read(qb, "表名", ...)：第一个参数不是字符串就忽略它。
    first、last 作用在这张表的日期列上（TableSpec.date_col），两头都含。where/params 是额外的 SQL 条件。"""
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
