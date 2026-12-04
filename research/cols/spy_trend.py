"""Example market series: SPY's total return over the past ~3 months (63 trading days). The same for all stocks on a given day.

    ql admin lab ablate --add-file research/cols/spy_trend.py --horizon 3

The ablation tool supplies portal point-in-time (on grade date D it sees only up to the D-1 close); see quantlab/research/lab/columns.py.
"""
from quantlab.research.lab import market


@market("spy_ret_3m")
def spy_ret_3m(portal, on):
    sid = int(portal.sids(["SPY"])["SPY"])
    px = portal.prices([sid], ("close",), bars=64, adjust="total")["close"]
    return float(px.iloc[-1] / px.iloc[0] - 1)
