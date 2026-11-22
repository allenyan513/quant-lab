"""接入器：每个数据集一个模块，负责"调哪个接口"和"返回的内容怎么变成表结构（quantlab/contracts/schemas.py）规定的表"。

每个模块分两半：
- fetch_*：调 FMP，有副作用，不好测。只做取数，不做任何清洗。
- 其余函数：把取到的内容变成表。**纯函数**，所有清洗规则都在这里，用样本测（tests/m1_data/）。

编排（先取什么后取什么、怎么提交）在 quantlab/data/update.py 和 load.py。
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from quantlab.data.fmp import FmpClient
from quantlab.data.store import Store, Txn

BENCHMARKS = ["SPY", "RSP", "IWM", "QQQ"]       # 基准 ETF：sid 固定是 1–4，首次装载时最先建


@dataclass
class Context:
    """一次更新里各个接入器共用的东西。"""
    store: Store                    # 打开时的版本
    txn: Txn                        # 这次更新的事务：接入器往里写，编排的一方提交
    fmp: FmpClient
    day: date                       # 更新到哪个交易日
    log: Callable[[str], None] = print
    issues: list[dict] = field(default_factory=list)      # 要人看的问题（进 data_issues）
    rows: dict[str, int] = field(default_factory=dict)    # 每张表这次写了多少行
    failed: list[str] = field(default_factory=list)       # 取不到的代码
    profiles: pd.DataFrame | None = None                  # 这次取到的 profile（加了 sid 列），别的步骤顺带用

    def read(self, table: str, *args, **kwargs) -> pd.DataFrame:
        """读一张表，看得到这次事务里已经写的内容。"""
        return self.txn.preview().read(table, *args, **kwargs)

    def write(self, table: str, df: pd.DataFrame) -> None:
        """按主键并进这张表。空表不写。"""
        if len(df):
            self.txn.append(table, df)
            self.rows[table] = self.rows.get(table, 0) + len(df)

    def issue(self, kind: str, sid: int | None = None, **detail) -> None:
        self.issues.append({"kind": kind, "sid": sid, "detail": detail})


def current_symbols(symbols: pd.DataFrame) -> pd.Series:
    """现在在用的代码：FMP 的写法 -> sid。symbols 是 symbols 表。"""
    now = symbols[symbols["end_date"].isna()]
    return pd.Series(now["sid"].to_numpy(), index=now["symbol_fmp"].to_numpy(), name="sid").astype("int64")
