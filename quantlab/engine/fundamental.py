"""基本面对象和字段对照表。

一个 Fundamental 是"某只证券在当前时刻的一行数据"的薄包装，属性的写法和 QC 一样
（f.market_cap、f.financial_statements.income_statement.net_income.twelve_months），背后查 fields.csv：
QC 的字段路径 → cross_section() 的一列，或者一个登记过的小函数（kind = special）。
访问对照表里没有的字段抛 FieldNotMapped，报错里有完整的路径。缺值一律是 float("nan")。

cross_section(portal) 是"当前时刻的横截面"：行索引 sid，全部来自 DataPortal，所以时点正确。
引擎在每个需要它的时刻算一次并缓存（同一个可见日共用）。
"""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import timedelta
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.contracts.errors import QuantLabError
from quantlab.data.portal import DataPortal

FIELDS_CSV = Path(__file__).with_name("fields.csv")
KINDS = ("number", "bool", "string", "date", "special")
QUARTER_GAP_DAYS = (80, 100)          # 和因子的 Inputs.consecutive 一样：相邻两期的期末相隔 80–100 天才算连续
FX_MAX_AGE_DAYS = 10                  # 汇率最多往前找 10 天

FLOW_ITEMS = ["revenue", "cost_of_revenue", "gross_profit", "operating_income", "pretax_income", "income_tax",
              "net_income", "ebitda", "interest_expense", "rd_expense", "sga_expense", "eps_diluted", "cfo", "capex",
              "fcf", "depreciation", "stock_comp", "dividends_paid", "buybacks"]
STOCK_ITEMS = ["total_assets", "total_current_assets", "cash_and_equivalents", "receivables", "inventory",
               "goodwill_intangibles", "total_liabilities", "total_current_liabilities", "short_term_debt",
               "long_term_debt", "total_debt", "total_equity", "minority_interest", "retained_earnings"]
NOT_MONEY = {"shares_diluted"}        # 不按汇率换算的科目
ITEMS = FLOW_ITEMS + STOCK_ITEMS + ["shares_diluted"]

SECURITY_TYPE_CODES = {"common": "ST00000001", "preferred": "ST00000002", "etf": "ST000000A1",
                       "fund": "ST000000A2", "other": "ST000000Z1"}
SECTOR_CODES = {"Basic Materials": 101, "Consumer Cyclical": 102, "Financial Services": 103, "Financial": 103,
                "Real Estate": 104, "Consumer Defensive": 205, "Healthcare": 206, "Utilities": 207,
                "Communication Services": 308, "Energy": 309, "Industrials": 310, "Technology": 311}


class FieldNotMapped(QuantLabError, AttributeError):
    """访问了字段对照表（quantlab/engine/fields.csv）里没有的基本面字段。"""

    def __init__(self, path: str):
        self.path = path
        super().__init__(f"fundamental field {path} is not in the mapping table quantlab/engine/fields.csv. To use it, add a row there")


# —— 对照表 ——


@dataclass
class Node:
    path: tuple[str, ...]
    children: dict[str, Node] = field(default_factory=dict)
    kind: str | None = None               # 叶子才有
    source: str | None = None
    note: str = ""

    @property
    def is_leaf(self) -> bool:
        return self.kind is not None


class FieldMap:
    """fields.csv 读成一棵属性树。"""

    def __init__(self, rows: list[dict]):
        self.root = Node(())
        self.rows = rows
        for r in rows:
            parts = tuple(r["path"].split("."))
            node = self.root
            for i, p in enumerate(parts):
                node = node.children.setdefault(p, Node(parts[:i + 1]))
            if r["kind"] not in KINDS:
                raise ValueError(f"fields.csv: kind {r['kind']!r} of {r['path']} is not one of {KINDS}")
            if node.is_leaf:
                raise ValueError(f"fields.csv: {r['path']} appears twice")
            node.kind, node.source, node.note = r["kind"], r["source"], r.get("note") or ""

    def node(self, path: tuple[str, ...]) -> Node | None:
        node = self.root
        for p in path:
            node = node.children.get(p)
            if node is None:
                return None
        return node

    def paths(self) -> list[str]:
        return [r["path"] for r in self.rows]


@cache
def field_map() -> FieldMap:
    with open(FIELDS_CSV, encoding="utf-8", newline="") as f:
        return FieldMap(list(csv.DictReader(f)))


# —— 横截面 ——


def cross_section(portal: DataPortal) -> pd.DataFrame:
    """行索引 sid：当时最后一个可见交易日有收盘价的全部证券。
    列：证券属性、最后一天的原始价和成交额、市值、最近四个连续季度各科目之和（<科目>_ttm）、
    最近一期各科目（<科目>_q0）、最近一期的接收日期和报告期末、几个比率。
    财报金额按最后一个可见交易日（最多往前 10 天）的汇率换成美元，和因子一致。"""
    vt = portal.visible_through
    if vt.year < 1900:
        return pd.DataFrame(index=pd.Index([], name="sid", dtype="int32"))
    sec = portal.securities()
    px = portal.prices(None, ("close", "volume"), first=vt, last=vt, adjust="raw")
    px = px.reset_index(level="date", drop=True)
    x = sec.join(px, how="inner")
    x = x[x["close"].notna()]
    x["price"] = x["close"].astype("float64")
    x["volume"] = x["volume"].astype("float64")
    x["dollar_volume"] = x["price"] * x["volume"]
    sids = [int(s) for s in x.index]

    cap = portal.market_cap(sids)
    x["market_cap"] = cap["market_cap"].reindex(x.index).astype("float64")
    x["shares"] = cap["shares"].reindex(x.index).astype("float64")

    best = (x.assign(_dv=x["dollar_volume"].fillna(-1.0), _sid=x.index)
            .sort_values(["_dv", "_sid"], ascending=[False, True]).drop_duplicates("company_id"))
    x["is_primary_share"] = x.index.isin(best.index)
    x["share_class_status"] = np.where(x["last_date"].isna() | (x["last_date"] >= pd.Timestamp(vt)), "A", "D")

    sectors = portal.sectors(sids)
    x["sector"] = sectors["sector"].reindex(x.index)

    st = _statements_usd(portal, sids)
    x = x.join(_statement_columns(st, x.index), how="left")
    x["has_statements"] = x["period_end_q0"].notna()

    cap_ok = x["market_cap"].where(x["market_cap"] > 0)
    equity = x["total_equity_q0"].where(x["total_equity_q0"] > 0)
    revenue = x["revenue_ttm"].where(x["revenue_ttm"] > 0)
    invested = x["total_debt_q0"].fillna(0.0) + x["total_equity_q0"]
    x["invested_capital_q0"] = invested
    x["earning_yield"] = x["net_income_ttm"] / cap_ok
    x["pe_ratio"] = x["market_cap"] / x["net_income_ttm"].where(x["net_income_ttm"] > 0)
    x["pb_ratio"] = x["market_cap"] / equity
    x["ps_ratio"] = x["market_cap"] / revenue
    x["fcf_yield"] = x["fcf_ttm"] / cap_ok
    x["book_value_per_share"] = x["total_equity_q0"] / x["shares"].where(x["shares"] > 0)
    x["roic"] = x["operating_income_ttm"] / invested.where(invested > 0)
    x["roe"] = x["net_income_ttm"] / equity
    x["roa"] = x["net_income_ttm"] / x["total_assets_q0"].where(x["total_assets_q0"] > 0)
    x["gross_margin"] = x["gross_profit_ttm"] / revenue
    x["operation_margin"] = x["operating_income_ttm"] / revenue
    x["net_margin"] = x["net_income_ttm"] / revenue
    x["debt_equity"] = x["total_debt_q0"] / equity
    x["eps_growth"] = x["eps_ttm"] / x["eps_prev_ttm"].where(x["eps_prev_ttm"] > 0) - 1
    num = x.select_dtypes("number").columns
    x[num] = x[num].replace([np.inf, -np.inf], np.nan)
    return x


def _statements_usd(portal: DataPortal, sids: list[int]) -> pd.DataFrame:
    """最近 8 期季报（每期可见的最新版本），金额换成美元。"""
    st = portal.statements(sids, "Q", last=8, columns=ITEMS)
    if st.empty:
        return st
    vt = portal.visible_through
    lo = (pd.Timestamp(st["period_end"].min()) - pd.Timedelta(days=1)).date()
    cur = portal.table("statements", columns=["sid", "period_end", "version", "currency"],
                       where="freq = 'Q' and period_end >= ?", params=[lo])
    st = st.merge(cur, on=["sid", "period_end", "version"], how="left")
    fx = portal.table("fx_daily", columns=["currency", "date", "usd_per_unit"],
                      where="date <= ? and date >= ?", params=[vt, vt - timedelta(days=FX_MAX_AGE_DAYS)],
                      order="currency, date")
    rate = fx.drop_duplicates("currency", keep="last").set_index("currency")["usd_per_unit"]
    r = st["currency"].map(rate)
    r = r.where(st["currency"] != "USD", 1.0).where(st["currency"].notna(), 1.0)   # 没写币种的当美元
    money = [c for c in ITEMS if c not in NOT_MONEY]
    st[money] = st[money].mul(r.to_numpy(), axis=0)                                 # 没有汇率 = 换不了 = 空
    return st


def _statement_columns(st: pd.DataFrame, index: pd.Index) -> pd.DataFrame:
    out = pd.DataFrame(index=index)
    if st.empty:
        for c in ITEMS:
            out[f"{c}_q0"] = np.nan
        for c in FLOW_ITEMS:
            out[f"{c}_ttm"] = np.nan
        out["period_end_q0"] = pd.NaT
        out["accepted_date"] = pd.NaT
        out["eps_q0"] = out["eps_ttm"] = out["eps_prev_ttm"] = np.nan
        return out
    q0 = st[st["q"] == 0].set_index("sid")
    for c in ITEMS:
        out[f"{c}_q0"] = q0[c].reindex(index).astype("float64")
    out["period_end_q0"] = pd.to_datetime(q0["period_end"]).reindex(index)
    accepted = pd.to_datetime(q0["accepted_at"]).dt.normalize()
    known = pd.to_datetime(q0["known_date"])
    use_known = q0["known_imputed"].fillna(False).astype(bool) | accepted.isna()
    out["accepted_date"] = known.where(use_known, accepted).reindex(index)

    def window(lo: int) -> tuple[pd.DataFrame, pd.Series]:
        d = st[(st["q"] >= lo) & (st["q"] < lo + 4)]
        ends = d.pivot(index="sid", columns="q", values="period_end").reindex(index=index, columns=range(lo, lo + 4))
        ok = ends.notna().all(axis=1)
        a, b = QUARTER_GAP_DAYS
        for k in range(lo, lo + 3):
            ok &= (ends[k] - ends[k + 1]).dt.days.between(a, b)
        return d, ok

    d, ok = window(0)
    sums = d.groupby("sid")[FLOW_ITEMS].sum(min_count=4) if len(d) else pd.DataFrame(columns=FLOW_ITEMS)
    counts = d.groupby("sid")[FLOW_ITEMS].count() if len(d) else pd.DataFrame(columns=FLOW_ITEMS)
    for c in FLOW_ITEMS:
        s = sums[c].where(counts[c] == 4).reindex(index).astype("float64")
        out[f"{c}_ttm"] = s.where(ok)
    d2, ok2 = window(4)
    prev = d2.groupby("sid")["eps_diluted"].sum(min_count=4) if len(d2) else pd.Series(dtype="float64")
    n2 = d2.groupby("sid")["eps_diluted"].count() if len(d2) else pd.Series(dtype="float64")
    out["eps_prev_ttm"] = prev.where(n2 == 4).reindex(index).astype("float64").where(ok2 & ok)
    out["eps_q0"] = out["eps_diluted_q0"]
    out["eps_ttm"] = out["eps_diluted_ttm"]
    return out


# —— 基本面对象 ——


class Section:
    """一个横截面，加上 sid → 行号，供 Fundamental 快速取值。"""

    def __init__(self, frame: pd.DataFrame, symbol_of):
        self.frame = frame
        self.symbol_of = symbol_of                      # sid -> Symbol
        self.pos = {int(s): i for i, s in enumerate(frame.index)}
        self._cols: dict[str, np.ndarray] = {}

    def value(self, sid: int, col: str):
        a = self._cols.get(col)
        if a is None:
            if col not in self.frame.columns:
                raise KeyError(col)
            a = self._cols[col] = self.frame[col].to_numpy()
        return a[self.pos[sid]]

    def fundamentals(self, sids=None) -> list[Fundamental]:
        sids = self.pos if sids is None else sids
        return [Fundamental(self, int(s)) for s in sids]


def _missing(v) -> bool:
    if v is None:
        return True
    try:
        return bool(pd.isna(v))
    except (TypeError, ValueError):
        return False


def _convert(kind: str, v):
    if kind == "number":
        if _missing(v):
            return float("nan")
        try:
            return float(v)
        except (TypeError, ValueError):
            return float("nan")
    if kind == "bool":
        return False if _missing(v) else bool(v)
    if kind == "string":
        return None if _missing(v) else str(v)
    if kind == "date":
        if _missing(v):
            return None
        return pd.Timestamp(v).to_pydatetime()
    raise ValueError(kind)


def _special(source: str, f: Fundamental):
    if source == "symbol":
        return f.symbol
    if source == "security_type":
        t = f._section.value(f._sid, "security_type")
        return SECURITY_TYPE_CODES.get(t, "ST000000Z1") if not _missing(t) else None
    if source == "sector_code":
        s = f._section.value(f._sid, "sector")
        return SECTOR_CODES.get(s, float("nan")) if not _missing(s) else float("nan")
    if source == "industry_code":
        return float("nan")
    raise KeyError(f"the special source {source!r} in fields.csv is not registered")


SPECIALS = ("symbol", "security_type", "sector_code", "industry_code")


def resolve(node: Node, f: Fundamental):
    if node.kind == "special":
        return _special(node.source, f)
    return _convert(node.kind, f._section.value(f._sid, node.source))


class _Branch:
    """属性树里的中间一层（f.financial_statements.income_statement ……）。"""

    __slots__ = ("_f", "_node")

    def __init__(self, f: Fundamental, node: Node):
        self._f, self._node = f, node

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        child = self._node.children.get(name)
        if child is None:
            raise FieldNotMapped(".".join((*self._node.path, name)))
        return resolve(child, self._f) if child.is_leaf else _Branch(self._f, child)

    def __float__(self) -> float:                       # QC 的多期字段可以直接当数用：取 value 或 twelve_months
        for name in ("value", "twelve_months", "one_year", "three_months"):
            child = self._node.children.get(name)
            if child is not None and child.is_leaf:
                return float(resolve(child, self._f))
        raise FieldNotMapped(".".join((*self._node.path, "value")))

    def __repr__(self) -> str:
        return f"<{'.'.join(self._node.path)}>"


class Fundamental:
    """一只证券在当前时刻的基本面。属性按 fields.csv 解析，访问到才算。"""

    __slots__ = ("_section", "_sid")

    def __init__(self, section: Section, sid: int):
        self._section, self._sid = section, sid

    @property
    def symbol(self):
        return self._section.symbol_of(self._sid)

    def __getattr__(self, name: str):
        if name.startswith("__"):
            raise AttributeError(name)
        child = field_map().root.children.get(name)
        if child is None:
            raise FieldNotMapped(name)
        return resolve(child, self) if child.is_leaf else _Branch(self, child)

    def __repr__(self) -> str:
        return f"Fundamental({self.symbol.value})"
