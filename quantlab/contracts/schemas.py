"""表结构。

写表时用它校验（quantlab/data/store.py 的 Txn.write）。假数据生成器和 FMP 的接入器都照着它产出数据。
列只能加，不能删、不能改名、不能改含义。

DataFrame 里的约定：
- 日期列（date32）写入时接受 datetime.date、字符串、datetime64；读出来是 datetime64[ns]（零点）。
- 整数列可以为空。没有空值时读出来是 int32；有空值时读出来是 pandas 的可空整数 Int32（空值为 pd.NA）。
- 字符串列的空值读出来是 None。
读出来的表都经过 normalize()，所以不管走哪条路，同一列的类型是一样的。
"""
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd
import pyarrow as pa

from .errors import SchemaError

F, S, D, B, INT, TS = "float64", "string", "date32", "bool", "int32", "timestamp[s]"

_ARROW = {F: pa.float64(), S: pa.string(), D: pa.date32(), B: pa.bool_(), INT: pa.int32(), TS: pa.timestamp("s")}


@dataclass(frozen=True)
class TableSpec:
    name: str
    layer: Literal["core", "features"]
    key: tuple[str, ...]
    columns: dict[str, str]               # 列名 -> 类型（上面的 F、S、D、B、INT、TS）
    date_col: str | None = None           # 这张表的"日期"是哪一列：用来记日期范围，也用来分区
    by_year: bool = False                 # True = 按 date_col 的年份分区；False = 整表一个分区
    visible: bool = True                  # False = 只给评估和模拟用，算法和因子读不到
    open_columns: bool = False            # True = 允许出现 columns 以外的 float64 列（features 的因子列）

    def arrow(self, df: pd.DataFrame) -> pa.Table:
        """校验并转成 pyarrow 表。不符合就抛 SchemaError，报错里写明是哪张表的哪一列。"""
        missing = [c for c in self.columns if c not in df.columns]
        if missing:
            raise SchemaError(f"{self.name}: missing columns {missing}")
        extra = [c for c in df.columns if c not in self.columns]
        if extra and not self.open_columns:
            raise SchemaError(f"{self.name}: unregistered extra columns {extra}")
        if df.duplicated(list(self.key)).any():
            raise SchemaError(f"{self.name}: duplicate primary key {self.key}")
        for k in self.key:
            if df[k].isna().any():
                raise SchemaError(f"{self.name}: primary key column {k} has nulls")
        if "known_date" in self.columns and df["known_date"].isna().any():
            raise SchemaError(f"{self.name}: known_date has nulls")
        types = {**self.columns, **{c: F for c in extra}}
        arrays, fields = [], []
        for col, kind in types.items():
            try:
                arrays.append(_to_arrow(df[col], kind))
            except (ValueError, TypeError, pa.ArrowInvalid, pa.ArrowTypeError, OverflowError) as e:
                raise SchemaError(f"{self.name}.{col}: cannot convert to {kind}: {e}") from e
            fields.append(pa.field(col, _ARROW[kind]))
        return pa.Table.from_arrays(arrays, schema=pa.schema(fields))

    def empty(self) -> pd.DataFrame:
        """一张符合结构的空表。"""
        return normalize(self.arrow(pd.DataFrame({c: [] for c in self.columns})).to_pandas(date_as_object=False))


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """把读出来的表整理成统一的类型：所有日期和时间列都是 datetime64[ns]。原地修改并返回。"""
    for col in df.columns:
        if df[col].dtype.kind == "M" and df[col].dtype != "datetime64[ns]":
            df[col] = df[col].astype("datetime64[ns]")
    return df


def _to_arrow(s: pd.Series, kind: str) -> pa.Array:
    if kind == D:
        days = _datetimes(s).to_numpy("datetime64[D]")
        return pa.array(days, type=pa.date32())
    if kind == TS:
        seconds = _datetimes(s).to_numpy("datetime64[s]")
        return pa.array(seconds, type=pa.timestamp("s"))
    if kind == F:
        return pa.array(pd.to_numeric(s, errors="raise").to_numpy("float64", na_value=np.nan), type=pa.float64())
    if kind == INT:
        return pa.Array.from_pandas(pd.array(s, dtype="Int32"), type=pa.int32())
    if kind == B:
        return pa.Array.from_pandas(pd.array(s, dtype="boolean"), type=pa.bool_())
    if kind == S:
        return pa.Array.from_pandas(pd.array(s, dtype="string"), type=pa.string())
    raise ValueError(kind)


def _datetimes(s: pd.Series) -> pd.Series:
    """日期列接受 datetime.date、datetime64 和 ISO 写法的字符串（2024-01-02）。别的写法报错，不去猜。"""
    return pd.to_datetime(s, format="ISO8601")


STATEMENT_ITEMS = [   # statements 的科目列，全部 float64。季度行的流量项是单季度的数，不是年初至今累计
    # 利润表
    "revenue", "cost_of_revenue", "gross_profit", "operating_income", "pretax_income", "income_tax", "net_income",
    "ebitda", "interest_expense", "rd_expense", "sga_expense", "eps_diluted", "shares_diluted",
    # 资产负债表
    "total_assets", "total_current_assets", "cash_and_equivalents", "receivables", "inventory", "goodwill_intangibles",
    "total_liabilities", "total_current_liabilities", "short_term_debt", "long_term_debt", "total_debt",
    "total_equity", "minority_interest", "retained_earnings",
    # 现金流量表
    "cfo", "capex", "fcf", "depreciation", "stock_comp", "dividends_paid", "buybacks",
]

FEATURE_BASE = ["sid", "date", "grid", "symbol", "company_id", "price", "market_cap", "adv_60d", "universe_rank",
                "in_universe", "stmt_age_days", "known_date"]          # features 里不是因子的列

_SPECS = [
    TableSpec("securities", "core", ("sid",), {
        "sid": INT, "company_id": S, "name": S, "exchange": S, "security_type": S, "is_adr": B, "share_class": S,
        "cik": S, "first_date": D, "last_date": D, "known_date": D}),
    TableSpec("symbols", "core", ("sid", "start_date"), {
        "sid": INT, "start_date": D, "end_date": D, "symbol_fmp": S, "symbol_pub": S, "known_date": D},
        date_col="start_date"),
    TableSpec("sectors", "core", ("sid", "date"), {
        "sid": INT, "date": D, "sector": S, "industry": S, "known_date": D}, date_col="date"),
    TableSpec("calendar", "core", ("date",), {"date": D, "is_half_day": B}, date_col="date"),
    TableSpec("prices_daily", "core", ("sid", "date"), {
        "sid": INT, "date": D, "open": F, "high": F, "low": F, "close": F, "volume": F, "known_date": D},
        date_col="date", by_year=True),
    TableSpec("splits", "core", ("sid", "date"), {"sid": INT, "date": D, "ratio": F, "known_date": D}, date_col="date"),
    TableSpec("dividends", "core", ("sid", "ex_date"), {"sid": INT, "ex_date": D, "amount": F, "known_date": D},
              date_col="ex_date"),
    TableSpec("delistings", "core", ("sid",), {"sid": INT, "last_date": D, "kind": S, "known_date": D},
              date_col="last_date", visible=False),
    TableSpec("market_cap", "core", ("sid", "date"), {
        "sid": INT, "date": D, "market_cap": F, "shares": F, "known_date": D}, date_col="date", by_year=True),
    TableSpec("fx_daily", "core", ("currency", "date"), {                 # 1 单位这种货币值多少美元；不存美元
        "currency": S, "date": D, "usd_per_unit": F, "known_date": D}, date_col="date"),
    # Ken French 数据库的 Fama-French 因子：只给研究和评估用，因子和模型读不到（2026-11-20）
    TableSpec("ff_factors", "core", ("freq", "date", "version"), {
        "freq": S, "date": D, "version": INT, "mkt_rf": F, "smb": F, "hml": F, "rmw": F, "cma": F, "mom": F, "rf": F,
        "known_date": D}, date_col="date", visible=False),
    TableSpec("statements", "core", ("sid", "freq", "period_end", "version"), {
        "sid": INT, "freq": S, "period_end": D, "version": INT, "fiscal_year": INT, "fiscal_period": S, "currency": S,
        "accepted_at": TS, "known_date": D, "known_imputed": B, **{c: F for c in STATEMENT_ITEMS}},
        date_col="period_end", by_year=True),
    TableSpec("earnings", "core", ("sid", "announce_date"), {
        "sid": INT, "announce_date": D, "period_end": D, "when": S, "eps_actual": F, "eps_estimate": F,
        "revenue_actual": F, "revenue_estimate": F, "known_date": D}, date_col="announce_date"),
    TableSpec("estimates", "core", ("sid", "date", "freq", "period_end"), {
        "sid": INT, "date": D, "freq": S, "period_end": D, "eps_avg": F, "eps_high": F, "eps_low": F,
        "revenue_avg": F, "n_analysts": INT, "known_date": D}, date_col="date", by_year=True),
    TableSpec("ratings", "core", ("sid", "date", "firm"), {
        "sid": INT, "date": D, "firm": S, "action": S, "from_grade": S, "to_grade": S, "known_date": D},
        date_col="date"),
    TableSpec("features", "features", ("sid", "date", "grid"), {
        "sid": INT, "date": D, "grid": S, "symbol": S, "company_id": S, "price": F, "market_cap": F, "adv_60d": F,
        "universe_rank": INT, "in_universe": B, "stmt_age_days": INT, "known_date": D},
        date_col="date", by_year=True, open_columns=True),
]

TABLES: dict[str, TableSpec] = {t.name: t for t in _SPECS}
