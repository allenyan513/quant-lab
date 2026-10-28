"""Strategy: what to hold, decided in five steps (QuantConnect's split, issue #87 A4).

    class MyStrategy(Strategy):
        name = "my_strategy"
        schedule = Schedule.month_end()
        fill = "next_close"                   # same_close | next_close | next_open
        params = {"min_mcap": 10e9}

        def select(self, ctx): ...                    # 1. which companies to consider
        def update(self, ctx, sids): ...              # 2. a score each: higher = better; NaN = no view
        def create_targets(self, ctx, scores): ...    # 3. weights summing to 1; None = keep holdings
        risk = (MaxSectorExposure(0.3),)              # 4. rules that cut the target (risk.py); default none
        execution = Execution(min_trade=0.005)        # 5. how the target is traded (execution.py)

The method names are QuantConnect's (Python API), one per step of its
algorithm framework - chosen 2026-10-28 so a strategy reads the same here
and there, and could later run on LEAN behind an adapter:

    qf                                  QuantConnect
    1 select(ctx)                       UniverseSelectionModel   select(algorithm, fundamental)
    2 update(ctx, sids)                 AlphaModel               update(algorithm, data) -> Insights
    3 create_targets(ctx, scores)       PortfolioConstructionModel  create_targets(algorithm, insights)
    4 risk: manage_risk(ctx, target)    RiskManagementModel      manage_risk(algorithm, targets)
    5 execution = Execution(...)        ExecutionModel           execute(algorithm, targets)
                                        (+ settings.minimum_order_margin_portfolio_percentage)

Where QuantConnect passes `algorithm`, qf passes the Context (the only way
to data, point in time). Two differences on purpose: update() returns one
number per company, not Insights (so study() can measure it as a factor),
and create_targets() returns weights - QC's PortfolioTarget.percent - not
share counts (the paper paths turn them into shares).

The steps are separate so the research tools can call update() alone
(the same code the backtest runs) and a portfolio or risk rule can change
without touching the scoring. decide() runs 1-4; every path then trades
the result by step 5. A strategy never sees anything but its Context.

`fill` is the short form of `execution = Execution(fill=...)`: a class
gives either (or both, if they agree) and gets both, kept in step.
"""

from __future__ import annotations

from dataclasses import replace

import pandas as pd

from qf.calendar import Calendar
from qf.data.context import Context
from qf.strategy.execution import FILLS, Execution
from qf.strategy.risk import Risk

__all__ = ["FILLS", "Schedule", "Strategy"]

RENAMED = {"universe": "select", "scores": "update", "target": "create_targets"}     # 2026-10-28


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
    risk: tuple[Risk, ...] = ()
    execution: Execution = Execution(fill="next_close")

    def __init_subclass__(cls, **kwargs) -> None:
        """Keep `fill` and `execution.fill` the same, whichever the class set;
        refuse the step names from before 2026-10-28 (a class still using
        them would silently run the base class's steps instead)."""
        super().__init_subclass__(**kwargs)
        old = sorted(set(cls.__dict__) & set(RENAMED))
        if old:
            raise TypeError(f"{cls.__name__}: " + ", ".join(f"{o}() is now {RENAMED[o]}()" for o in old)
                            + " (QuantConnect's names, qf/strategy/base.py)")
        ex = cls.execution
        if not isinstance(ex, Execution):          # a property built from params: its fill stays `fill`'s
            return
        if "execution" in cls.__dict__ and ex.fill is not None:
            if "fill" in cls.__dict__ and cls.fill != ex.fill:
                raise TypeError(f"{cls.__name__}: fill={cls.fill!r} but execution.fill={ex.fill!r}; give one")
            cls.fill = ex.fill
        elif ex.fill != cls.fill:
            cls.execution = replace(ex, fill=cls.fill)

    def __init__(self, **params) -> None:
        unknown = set(params) - set(type(self).params)
        if unknown:
            raise TypeError(f"{type(self).__name__}: unknown params {sorted(unknown)}")
        self.params = {**type(self).params, **params}

    def select(self, ctx: Context) -> pd.Index:
        return ctx.universe()

    def update(self, ctx: Context, sids: pd.Index) -> pd.Series:
        raise NotImplementedError

    def create_targets(self, ctx: Context, scores: pd.Series) -> pd.Series | None:
        raise NotImplementedError

    def decide(self, ctx: Context) -> pd.Series | None:
        """Steps 1-4: the target weights after the risk rules (None = keep holdings)."""
        sids = self.select(ctx)
        target = self.create_targets(ctx, self.update(ctx, sids))
        if target is None:
            return None
        for rule in self.risk:
            target = rule.manage_risk(ctx, target)
        return target

    def describe(self) -> dict:
        """What the run records. risk / execution appear only when set, so a
        strategy without them keeps the record (and registry version) it had."""
        out = {"name": self.name, "class": f"{type(self).__module__}.{type(self).__qualname__}",
               "params": self.params, "schedule": repr(self.schedule), "fill": self.fill}
        if self.risk:
            out["risk"] = [r.describe() for r in self.risk]
        if not self.execution.default:
            out["execution"] = {k: v for k, v in self.execution.describe().items() if k != "fill"}
        return out
