"""新列的三种来源。

A. 已有的列：features 表里的列（登记过的因子，或者 market_cap 这样的基础列）。面板里本来就有。
B. 原型列：一个函数，每个评级日给每只股票一个数，还没写进 features 表。

       from quantlab.research.lab import column

       @column("rate_beta")
       def rate_beta(portal, on, sids):        # 返回行索引为 sid 的 Series
           ...

C. 市场序列：一个函数，每个评级日给一个数，所有股票相同（国债变化、SPY 的趋势……）。

       from quantlab.research.lab import market

       @market("spy_ret_3m")
       def spy_ret_3m(portal, on):              # 返回一个数
           ...

时点由工具保证：评级日 D 交给函数的 portal 是 DataPortal(store, as_of=D)（D 的 00:00），只看得到 D−1 收盘为止的数据，
和 features 表的因子同一个规则。它不能直接读仓库（store），at() 也只能往前不能往后，所以偷看不了未来。
算好的列按"数据版本 + 函数的源代码"缓存，函数改了就重算。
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

COLUMNS: dict[str, Callable] = {}       # 原型列：name -> func(portal, on, sids) -> Series
MARKETS: dict[str, Callable] = {}       # 市场序列：name -> func(portal, on) -> float


def column(name: str):
    """登记一个原型列。同名的再登记一次会覆盖（notebook 里改了函数重跑）。"""
    def wrap(func):
        COLUMNS[name] = func
        return func
    return wrap


def market(name: str):
    """登记一个市场序列。"""
    def wrap(func):
        MARKETS[name] = func
        return func
    return wrap


def load_file(path: str | Path) -> tuple[list[str], list[str]]:
    """执行一个写了 @column / @market 的文件，返回 (它登记的原型列, 它登记的市场序列)。"""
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
    """原型函数拿到的 DataPortal：不能直接读仓库（store）；at() 只能换到不晚于现在的时刻（往前看可以，往后看不行）。
    放开"往前"是因为因子库的函数（factors.api.inputs、universe）内部会调 portal.at(评级日)。"""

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
    """原型列：面板里每个评级日调一次函数。返回和面板同索引的 Series（float，算不出为空）。"""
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
    """市场序列：每个评级日调一次函数，结果铺到那天的每一行。返回和面板同索引的 Series。"""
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
