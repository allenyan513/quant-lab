"""Ingesters: QuantLab's own rules for each dataset, whatever source it came from.

The data source (quantlab/data/providers/) answers rows of QuantLab's tables; what is done with them here does not
depend on the source: how a listed code maps to a sid (securities.py), statement versions (statements.py), market caps
carried through splits (prices.py), delistings (delistings.py), sector history (sectors.py). **Pure functions**, tested
with samples (tests/data/).

Orchestration (what to fetch first, what next, how to commit) is in quantlab/data/update.py and load.py.
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from quantlab.data.providers.base import Provider
from quantlab.data.store import Store, Txn

# benchmark ETFs: sid is fixed at 1-4 and they are created first in the first load
BENCHMARKS = ["SPY", "RSP", "IWM", "QQQ"]
# other ETFs we keep (issue #411): the screener is asked for stocks only, so they are named here. A code added here is
# registered by the next daily update, which fetches its whole history (update.py, _new_history). Never drop one: it
# would count as delisted once its prices stop.
ETFS = ["SHY", "IEI", "IEF", "TLT", "AGG", "VEU", "VWO", "EMB"]


@dataclass
class Context:
    """What the ingesters share within one update."""
    store: Store                    # version of the store when opened
    txn: Txn                        # the transaction of this update: ingesters write into it, the orchestrator commits
    source: Provider | None         # where the data comes from (None: a step that fetches nothing, like Fama-French)
    day: date                       # which trading day it is being updated to
    log: Callable[[str], None] = print
    issues: list[dict] = field(default_factory=list)      # issues for a human to look at (go to data_issues)
    rows: dict[str, int] = field(default_factory=dict)    # how many rows were written to each table this time
    failed: list[str] = field(default_factory=list)       # codes that could not be fetched
    # profiles fetched this time (with a sid column added), which other steps use along the way
    profiles: pd.DataFrame | None = None

    def read(self, table: str, *args, **kwargs) -> pd.DataFrame:
        """Read a table, seeing what has already been written in this transaction."""
        return self.txn.preview().read(table, *args, **kwargs)

    def write(self, table: str, df: pd.DataFrame) -> None:
        """Merge into this table by primary key. An empty table is not written."""
        if len(df):
            self.txn.append(table, df)
            self.rows[table] = self.rows.get(table, 0) + len(df)

    def issue(self, kind: str, sid: int | None = None, **detail) -> None:
        self.issues.append({"kind": kind, "sid": sid, "detail": detail})


def current_symbols(symbols: pd.DataFrame) -> pd.Series:
    """Codes in use now: FMP spelling -> sid. symbols is the symbols table."""
    now = symbols[symbols["end_date"].isna()]
    return pd.Series(now["sid"].to_numpy(), index=now["symbol_fmp"].to_numpy(), name="sid").astype("int64")
