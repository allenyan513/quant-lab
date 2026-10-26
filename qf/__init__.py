"""qf - the quant-lab framework.

A strategy says what it wants to hold at a moment; qf does the rest: data
(only what was known then), the clock, trading, costs, reports, the paper
ledger. Design: docs/framework-design.md.

M1 (this version): the data layer - DataStore, Calendar, Context.
"""

from qf.calendar import Calendar
from qf.data.context import Context, Data
from qf.data.store import DataStore

__all__ = ["Calendar", "Context", "Data", "DataStore"]
