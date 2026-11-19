"""因子的登记和取数工具（M2 文档 4.1 节）。

一个因子 = 一个只做算术的函数：输入是框架按时点规则取好的 Inputs，输出是行索引为 sid 的 Series，
越大越好，算不出为空。用 @factor 登记，名字就是 features 表里的列名（契约 K2、K6）。

**和旧系统在"晚报财报"上的差别**（重要）：旧系统的数据是"每月一张快照"，财报在评级日之后才公布的那一期
被标成 late_filing，基本面因子整个作废。新系统的数据是时点正确的，评级日看不到还没公布的财报，自然就用
**上一期**。所以不再有 late_filing，换成 stmt_age_days 和 200 天的新鲜度规则（fresh）。这会让一小部分股票
（约 2%）从"不评级"变成"用上一期的数评级"。
"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import pandas as pd

MAX_STMT_AGE = 200                  # 最近一期财报的期末超过 200 天：基本面因子算作未知（沿用旧规则）
QUARTER_GAP_DAYS = (80, 100)        # 相邻两个季度的期末相隔多少天才算"连续"


@dataclass(frozen=True)
class Factor:
    name: str
    func: Callable[["Inputs"], pd.Series]     # 返回行索引为 sid 的 Series，越大越好，算不出为空
    quarters: int = 0                         # 需要最近几个季度的报表（0 = 不需要）
    bars: int = 0                             # 需要最近几根日线（0 = 不需要）
    source: str = ""                          # 出处：论文、旧研究的编号
    note: str = ""                            # 和旧定义（Morningstar 口径）的差别


FACTORS: dict[str, Factor] = {}


def factor(name: str, *, quarters: int = 0, bars: int = 0, source: str = "", note: str = ""):
    """登记一个因子。名字重复就报错。"""
    def wrap(func):
        if name in FACTORS:
            raise ValueError(f"因子 {name} 重复登记")
        FACTORS[name] = Factor(name, func, quarters, bars, source, note)
        return func
    return wrap


@dataclass
class Inputs:
    """一个评级日的输入。框架按时点规则取好，因子函数只做算术。

    on：评级日 D。
    base：universe() 的结果，行索引 sid。因子的结果都对齐到 base.index。
    q：portal.statements(..., "Q", last=N) 的长表，q=0 是可见的最近一期；不需要报表时为 None。
    close：全复权收盘价的宽表，行是日期（升序），列是 sid；不需要日线时为 None。"""
    on: date
    base: pd.DataFrame
    q: pd.DataFrame | None = None
    close: pd.DataFrame | None = None

    def item(self, name: str, q: int = 0) -> pd.Series:
        """某个科目第 q 期（0 = 最近一期）的值。"""
        d = self.q[self.q["q"] == q].set_index("sid")[name]
        return d.reindex(self.base.index).astype("float64")

    def quarters(self, name: str, n: int) -> pd.DataFrame:
        """最近 n 期，宽表：行索引 sid，列 0..n-1（0 是最近）。没有的期为空。"""
        d = self.q[self.q["q"] < n]
        wide = d.pivot(index="sid", columns="q", values=name) if len(d) else pd.DataFrame()
        return wide.reindex(index=self.base.index, columns=range(n)).astype("float64")

    def consecutive(self, n: int) -> pd.Series:
        """最近 n 期都在、而且相邻两期的期末相隔 80–100 天。行索引 sid，布尔。"""
        d = self.q[self.q["q"] < n]
        if d.empty:
            return pd.Series(False, index=self.base.index)
        ends = d.pivot(index="sid", columns="q", values="period_end").reindex(columns=range(n))
        ok = ends.notna().all(axis=1)
        lo, hi = QUARTER_GAP_DAYS
        for k in range(n - 1):
            gap = (ends[k] - ends[k + 1]).dt.days
            ok &= gap.between(lo, hi)
        return ok.reindex(self.base.index, fill_value=False).astype(bool)

    def ttm(self, name: str) -> pd.Series:
        """最近四个季度之和。四期必须都有值、而且连续（相邻两期的期末相隔 80–100 天），否则为空。"""
        four = self.quarters(name, 4)
        s = four.sum(axis=1, min_count=4)
        return s.where(self.consecutive(4))

    def in_usd(self, n: int) -> pd.Series:
        """最近 n 期的报表是不是都以美元报告。行索引 sid，布尔；没有财报的为假。
        q 里没有 currency 列时（手造的输入）当作都是美元。"""
        if "currency" not in self.q.columns:
            return pd.Series(True, index=self.base.index)
        d = self.q[self.q["q"] < n]
        g = (d["currency"] == "USD").groupby(d["sid"]).agg(["all", "size"])
        usd = g["all"] & (g["size"] == n)
        return usd.reindex(self.base.index, fill_value=False).astype(bool)

    def age_days(self) -> pd.Series:
        """最近一期的报告期末距离评级日多少天。没有财报为空。"""
        end = pd.to_datetime(self.q[self.q["q"] == 0].set_index("sid")["period_end"])
        return (pd.Timestamp(self.on) - end).dt.days.reindex(self.base.index)


def fresh(x: Inputs, s: pd.Series) -> pd.Series:
    """最近一期财报的期末超过 200 天的，基本面因子算作未知。"""
    return s.where(x.age_days() <= MAX_STMT_AGE)
