"""Strategy: what to hold, decided in three steps.

    class MyStrategy(Strategy):
        name = "my_strategy"
        schedule = Schedule.month_end()
        fill = "next_close"                   # same_close | next_close | next_open
        params = {"min_mcap": 10e9}

        def universe(self, ctx): ...          # which companies to consider
        def scores(self, ctx, sids): ...      # higher = better; NaN = no view
        def target(self, ctx, scores): ...    # weights summing to 1; None = keep holdings

The three steps are separate so the research tools can call scores() alone
(the same code the backtest runs) and a portfolio rule can change without
touching the scoring. A strategy never sees anything but its Context.
"""

from __future__ import annotations

import pandas as pd

from qf.calendar import Calendar
from qf.data.context import Context

FILLS = ("same_close", "next_close", "next_open")


class Schedule:
    """When the framework asks the strategy for a target."""

    def __init__(self, kind: str) -> None:
        if kind not in ("month_end", "week_end", "daily"):
            raise ValueError(f"unknown schedule {kind!r}")
        self.kind = kind

    @classmethod
    def month_end(cls) -> "Schedule":
        return cls("month_end")

    @classmethod
    def week_end(cls) -> "Schedule":
        return cls("week_end")

    @classmethod
    def daily(cls) -> "Schedule":
        return cls("daily")

    def dates(self, cal: Calendar, start, end) -> pd.DatetimeIndex:
        if self.kind == "month_end":
            return cal.month_ends(start, end)
        if self.kind == "week_end":
            return cal.week_ends(start, end)
        return cal.sessions(start, end)

    def __repr__(self) -> str:
        return f"Schedule.{self.kind}()"


class Strategy:
    name: str = "strategy"
    family: str | None = None           # the registry's trial family; None = name (qf/runs.py)
    schedule: Schedule = Schedule.month_end()
    fill: str = "next_close"
    params: dict = {}

    def __init__(self, **params) -> None:
        unknown = set(params) - set(type(self).params)
        if unknown:
            raise TypeError(f"{type(self).__name__}: unknown params {sorted(unknown)}")
        self.params = {**type(self).params, **params}

    def universe(self, ctx: Context) -> pd.Index:
        return ctx.universe()

    def scores(self, ctx: Context, sids: pd.Index) -> pd.Series:
        raise NotImplementedError

    def target(self, ctx: Context, scores: pd.Series) -> pd.Series | None:
        raise NotImplementedError

    def decide(self, ctx: Context) -> pd.Series | None:
        sids = self.universe(ctx)
        return self.target(ctx, self.scores(ctx, sids))

    def describe(self) -> dict:
        return {"name": self.name, "class": f"{type(self).__module__}.{type(self).__qualname__}",
                "params": self.params, "schedule": repr(self.schedule), "fill": self.fill}
