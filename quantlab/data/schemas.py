"""Table schemas.

Used to validate writes (Txn.write in quantlab/data/store.py). The fake-data generator and the FMP ingester both produce data according to it.
Columns can only be added: never deleted, renamed or given a different meaning; a change other than an addition goes under "Risk" in the PR
for Allen (CLAUDE.md rule 3; tests/test_contracts.py checks).

Conventions in a DataFrame:
- Date columns (date32) accept datetime.date, strings and datetime64 on write; they read back as datetime64[ns] (midnight).
- Integer columns may be null. With no nulls they read back as int32; with nulls they read back as pandas' nullable integer Int32 (null is pd.NA).
- Null in a string column reads back as None.
Every table read back goes through normalize(), so whichever path it takes, the type of a given column is the same.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal

from quantlab.core.errors import SchemaError

if TYPE_CHECKING:
    import pandas as pd
    import pyarrow as pa

# numpy, pandas and pyarrow are imported inside the functions that convert data, not here: the console API reads TABLES (names, columns)
# and must not pay for them (2026-11-27, issue #268; tests/web/test_modules.py)

F, S, D, B, INT, TS = "float64", "string", "date32", "bool", "int32", "timestamp[s]"


def _arrow_type(kind: str):
    import pyarrow as pa  # lazy: loads pyarrow
    return {F: pa.float64(), S: pa.string(), D: pa.date32(), B: pa.bool_(), INT: pa.int32(), TS: pa.timestamp("s")}[kind]


@dataclass(frozen=True)
class TableSpec:
    name: str
    layer: Literal["core", "features"]
    key: tuple[str, ...]
    columns: dict[str, str]               # column name -> type (F, S, D, B, INT, TS above)
    date_col: str | None = None           # which column is this table's "date": used to record the date range and also to partition
    by_year: bool = False                 # True = partition by the year of date_col; False = one partition for the whole table
    visible: bool = True                  # False = only for evaluation and simulation, algorithms and features cannot read it
    open_columns: bool = False            # True = float64 columns beyond columns are allowed (the feature columns of features)
    source: str | None = "FMP"            # where the rows come from, recorded in each run's run.json; None = made by QuantLab from other tables

    def arrow(self, df: pd.DataFrame) -> pa.Table:
        """Validate and convert to a pyarrow table. On a mismatch raise SchemaError that names the table and column."""
        import pyarrow as pa  # lazy: loads pyarrow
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
            fields.append(pa.field(col, _arrow_type(kind)))
        return pa.Table.from_arrays(arrays, schema=pa.schema(fields))

    def empty(self) -> pd.DataFrame:
        """An empty table that matches the schema."""
        import pandas as pd  # lazy: loads pandas
        return normalize(self.arrow(pd.DataFrame({c: [] for c in self.columns})).to_pandas(date_as_object=False))


def normalize(df: pd.DataFrame) -> pd.DataFrame:
    """Normalize a table read back to uniform types: every date and time column is datetime64[ns]. Modifies in place and returns it."""
    for col in df.columns:
        if df[col].dtype.kind == "M" and df[col].dtype != "datetime64[ns]":
            df[col] = df[col].astype("datetime64[ns]")
    return df


def _to_arrow(s: pd.Series, kind: str) -> pa.Array:
    import numpy as np  # lazy: loads numpy
    import pandas as pd  # lazy: loads pandas
    import pyarrow as pa  # lazy: loads pyarrow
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
    """Date columns accept datetime.date, datetime64 and ISO-format strings (2024-01-02). Other formats raise, with no guessing."""
    import pandas as pd  # lazy: loads pandas
    return pd.to_datetime(s, format="ISO8601")


STATEMENT_ITEMS = [   # statement line items of statements, all float64. Flow items in quarterly rows are single-quarter numbers, not year-to-date
    # income statement
    "revenue", "cost_of_revenue", "gross_profit", "operating_income", "pretax_income", "income_tax", "net_income",
    "ebitda", "interest_expense", "rd_expense", "sga_expense", "eps_diluted", "shares_diluted",
    # balance sheet
    "total_assets", "total_current_assets", "cash_and_equivalents", "receivables", "inventory", "goodwill_intangibles",
    "total_liabilities", "total_current_liabilities", "short_term_debt", "long_term_debt", "total_debt",
    "total_equity", "minority_interest", "retained_earnings",
    # cash flow statement
    "cfo", "capex", "fcf", "depreciation", "stock_comp", "dividends_paid", "buybacks",
]

FEATURE_BASE = ["sid", "date", "grid", "symbol", "company_id", "price", "market_cap", "adv_60d", "universe_rank",
                "in_universe", "stmt_age_days", "known_date"]          # columns of features that are not features

_SPECS = [
    TableSpec("securities", "core", ("sid",), {
        "sid": INT, "company_id": S, "name": S, "exchange": S, "security_type": S, "is_adr": B, "share_class": S,
        "cik": S, "first_date": D, "last_date": D, "known_date": D}),
    TableSpec("symbols", "core", ("sid", "start_date"), {
        "sid": INT, "start_date": D, "end_date": D, "symbol_fmp": S, "symbol_pub": S, "known_date": D},
        date_col="start_date"),
    TableSpec("sectors", "core", ("sid", "date"), {
        "sid": INT, "date": D, "sector": S, "industry": S, "known_date": D}, date_col="date"),
    TableSpec("calendar", "core", ("date",), {"date": D, "is_half_day": B}, date_col="date",
              source="exchange_calendars (XNYS)"),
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
    TableSpec("fx_daily", "core", ("currency", "date"), {                 # what 1 unit of this currency is worth in USD; USD is not stored
        "currency": S, "date": D, "usd_per_unit": F, "known_date": D}, date_col="date"),
    # US Treasury yields by maturity, as a fraction a year (0.0373 = 3.73%), one row per trading day the bond market quoted (2026-12-18);
    # month1 is the engine's benchmark rate for interest on cash
    TableSpec("treasury_daily", "core", ("date",), {
        "date": D, "month1": F, "month2": F, "month3": F, "month6": F, "year1": F, "year2": F, "year3": F, "year5": F, "year7": F, "year10": F, "year20": F, "year30": F, "known_date": D}, date_col="date"),
    # Fama-French factors from the Ken French database: for research and evaluation only, features and models cannot read them (2026-11-20)
    TableSpec("ff_factors", "core", ("freq", "date", "version"), {
        "freq": S, "date": D, "version": INT, "mkt_rf": F, "smb": F, "hml": F, "rmw": F, "cma": F, "mom": F, "rf": F,
        "known_date": D}, date_col="date", visible=False, source="Ken French Data Library"),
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
    # Values a reviewer judged "wrong" on the console's Review page (data_reviews, verdict "wrong"): DataPortal blanks them
    # in every read. Copied from reviews.csv beside the data by the daily update, so verdicts travel with the data version (2026-12-02).
    TableSpec("wrong_values", "core", ("kind", "sid", "date"), {"kind": S, "sid": INT, "date": D}, visible=False,
              source=None),
    TableSpec("features", "features", ("sid", "date", "grid"), {
        "sid": INT, "date": D, "grid": S, "symbol": S, "company_id": S, "price": F, "market_cap": F, "adv_60d": F,
        "universe_rank": INT, "in_universe": B, "stmt_age_days": INT, "known_date": D},
        date_col="date", by_year=True, open_columns=True, source=None),
]

TABLES: dict[str, TableSpec] = {t.name: t for t in _SPECS}
