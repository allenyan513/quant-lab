"""Step 4 of a strategy: risk rules that cut the target before it is traded.

    class MyStrategy(Strategy):
        risk = (MaxSectorExposure(0.3), MaxWeight(0.05))   # applied in this order

        # or from params, so a backtest can try other limits:
        @property
        def risk(self):
            return (MaxSectorExposure(self.params["sector_cap"]),)

QuantConnect's step 4 (issue #87 A4 / A6), with its names: a rule is
QC's RiskManagementModel and manage_risk(ctx, target) its
manage_risk(algorithm, targets) - it takes the targets and returns them
cut. MaxSectorExposure is QC's MaximumSectorExposureRiskManagementModel;
MaxWeight has no QC model (QC caps a holding in portfolio construction).

Strategy.decide() runs select -> update -> create_targets, then each rule here
in turn on the target weights; a target of None (keep holdings) is not
touched. Every path that asks a strategy for a decision - both backtest
engines, the shadow ledger, IBKR paper - goes through decide(), so the
rules hold in all of them.

What a rule cuts goes to cash, not to the other holdings: a rule says
"no more than this", not "rebalance into the rest" (that is portfolio
construction - construct.max_weight spreads the excess instead). The
next decision starts from the target again.

These rules look only at the target at the decision. Rules that watch the
holdings every session (stop-loss, trailing stop, drawdown) are the next
step: they need the engine to keep entry prices and peaks.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass

import pandas as pd

from qf.data.context import Context


class Risk:
    def manage_risk(self, ctx: Context, target: pd.Series) -> pd.Series:
        raise NotImplementedError

    def describe(self) -> dict:
        return {"model": type(self).__name__, **asdict(self)}


@dataclass(frozen=True)
class MaxWeight(Risk):
    """No holding above `cap` of NAV, long or short; the excess to cash."""
    cap: float

    def __post_init__(self) -> None:
        if not 0 < self.cap <= 1:
            raise ValueError(f"MaxWeight cap is a share of NAV in (0, 1], not {self.cap!r}")

    def manage_risk(self, ctx: Context, target: pd.Series) -> pd.Series:
        return target.clip(-self.cap, self.cap)


@dataclass(frozen=True)
class MaxSectorExposure(Risk):
    """No sector above `cap` of NAV, counted gross (|long| + |short|, as
    QC's MaximumSectorExposureRiskManagementModel). A sector over the cap
    is scaled down, every name in it by the same factor; the cut goes to
    cash. A company with no sector is left alone (it is in no group to
    cap - QC skips those too)."""
    cap: float

    def __post_init__(self) -> None:
        if not 0 < self.cap <= 1:
            raise ValueError(f"MaxSectorExposure cap is a share of NAV in (0, 1], not {self.cap!r}")

    def manage_risk(self, ctx: Context, target: pd.Series) -> pd.Series:
        if target.empty:
            return target
        sector = ctx.sector(target.index).reindex(target.index)
        gross = target.abs().groupby(sector).sum()
        scale = (self.cap / gross[gross > self.cap]).reindex(sector).fillna(1.0)
        return target * scale.to_numpy()
