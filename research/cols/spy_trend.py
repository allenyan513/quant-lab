"""市场序列的例子：SPY 过去约 3 个月（63 个交易日）的总收益。同一天所有股票相同。

    ql lab ablate --add-file research/cols/spy_trend.py --horizon 3

portal 由消融工具按时点给（评级日 D 只看得到 D−1 收盘为止），见 quantlab/research/lab/columns.py。
"""
from quantlab.research.lab import market


@market("spy_ret_3m")
def spy_ret_3m(portal, on):
    sid = int(portal.sids(["SPY"])["SPY"])
    px = portal.prices([sid], ("close",), bars=64, adjust="total")["close"]
    return float(px.iloc[-1] / px.iloc[0] - 1)
