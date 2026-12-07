"""Feature registration and data-access helpers.

A feature = a function that only does arithmetic: the input is the Inputs the framework fetched under the point-in-time
rules, the output is a Series indexed by sid,
larger is better, empty when it cannot be computed. Register with @feature; the name is the column name in the features
table.

**Difference from the old system on "late statements"** (important): the old data was "one snapshot per month", and a
statement published after the rating date
was marked late_filing and the fundamental features were voided entirely. The new data is point-in-time correct: on a
rating date an unpublished statement is not visible, so it naturally uses
**the previous period**. So late_filing is gone, replaced by stmt_age_days and a 200-day freshness rule (fresh). This
turns a small share of stocks
(about 2%) from "not rated" into "rated on the previous period's numbers".

pandas is imported inside the Inputs methods that compute: the console's feature library reads FEATURES (names, notes) at startup (issue #268).
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import pandas as pd

MAX_STMT_AGE = 200                  # period end of the latest statement is over 200 days old: fundamental features count as unknown (old rule kept)
QUARTER_GAP_DAYS = (80, 100)        # how many days apart the period ends of adjacent quarters may be to count as "consecutive"


@dataclass(frozen=True)
class Feature:
    name: str
    func: Callable[[Inputs], pd.Series]     # returns a Series indexed by sid, larger is better, empty when it cannot be computed
    quarters: int = 0                         # how many recent quarterly statements are needed (0 = none)
    bars: int = 0                             # how many recent daily bars are needed (0 = none)
    volume_bars: int = 0                      # how many recent days of turnover are needed (0 = none)
    source: str = ""                          # source: paper, id of an old study
    note: str = ""                            # difference from the old definition (Morningstar basis)


FEATURES: dict[str, Feature] = {}


def feature(name: str, *, quarters: int = 0, bars: int = 0, volume_bars: int = 0, source: str = "", note: str = ""):
    """Register a feature. A duplicate name is an error."""
    def wrap(func):
        if name in FEATURES:
            raise ValueError(f"Feature {name} is registered twice")
        FEATURES[name] = Feature(name, func, quarters, bars, volume_bars, source, note)
        return func
    return wrap


@dataclass
class Inputs:
    """The inputs for one rating date. The framework fetches them under the point-in-time rules; feature functions only
    do arithmetic.

    on: the rating date D.
    base: the result of universe(), indexed by sid. Feature results are all aligned to base.index.
    q: long table of portal.statements(..., "Q", last=N), q=0 is the latest visible period; amounts are already in USD,
    with extra columns currency and usd_rate.
          None when no statements are needed.
    close: wide table of fully adjusted close prices, rows are dates (ascending), columns are sid; None when no daily
    bars are needed.
    dollar_volume: wide table of daily turnover (close x volume), same row/column rules as close; None when not
    needed."""
    on: date
    base: pd.DataFrame
    q: pd.DataFrame | None = None
    close: pd.DataFrame | None = None
    dollar_volume: pd.DataFrame | None = None

    def item(self, name: str, q: int = 0) -> pd.Series:
        """Value of an item for period q (0 = the latest)."""
        d = self.q[self.q["q"] == q].set_index("sid")[name]
        return d.reindex(self.base.index).astype("float64")

    def quarters(self, name: str, n: int) -> pd.DataFrame:
        """The latest n periods as a wide table: row index sid, columns 0..n-1 (0 is the latest). Missing periods are
        empty."""
        import pandas as pd  # lazy: loads pandas
        d = self.q[self.q["q"] < n]
        wide = d.pivot(index="sid", columns="q", values=name) if len(d) else pd.DataFrame()
        return wide.reindex(index=self.base.index, columns=range(n)).astype("float64")

    def consecutive(self, n: int) -> pd.Series:
        """The latest n periods all exist and the period ends of adjacent periods are 80-100 days apart. Row index sid,
        boolean."""
        import pandas as pd  # lazy: loads pandas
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
        """Sum of the latest four quarters. All four must have values and be consecutive (adjacent period ends 80-100
        days apart), otherwise empty."""
        four = self.quarters(name, 4)
        s = four.sum(axis=1, min_count=4)
        return s.where(self.consecutive(4))

    def age_days(self) -> pd.Series:
        """Days from the period end of the latest statement to the rating date. Empty when there is no statement."""
        import pandas as pd  # lazy: loads pandas
        end = pd.to_datetime(self.q[self.q["q"] == 0].set_index("sid")["period_end"])
        return (pd.Timestamp(self.on) - end).dt.days.reindex(self.base.index)


def fresh(x: Inputs, s: pd.Series) -> pd.Series:
    """If the period end of the latest statement is over 200 days old, fundamental features count as unknown."""
    return s.where(x.age_days() <= MAX_STMT_AGE)
