"""短期交易信号的第一个模型（issue #145）：未来 7 个交易日的涨幅在股票池里排第几。

训练出来的模型（LightGBM，5 个模型取平均），树放在 <数据目录>/models/short_v1/model.json.gz
（格式、规矩见 _trained.py）。研究和成绩见 research/02_grades_short/5、6、7 号 notebook。

和研究原型（26 个特征）的差别：没有 ey_own_pct（盈利收益率在自己过去 3 年里的位置，正式的因子表里还没有）；
ret_21d、mom_12_1 换成已有的 reversal_1m（符号相反，对树没有影响）、momentum_12_1。

每只股票都打分（树自己会处理缺的因子），所以没有"不评级"的原因。
**score 会读模型文件**（只读一次，核对 sha256）：这是"score 是纯函数"的例外，文件写了就不改，所以同样的输入永远是同样的分数。
"""
from datetime import date

import pandas as pd

from . import _trained

VERSION = "short_v1"
PRODUCT = "grades_short"
SCHEMA = 2
UNIVERSE = "us_top3000_adv1m"
HORIZON_DAYS = 7
FEATURES = ["ret_1d", "ret_3d", "ret_5d", "ret_10d", "reversal_1m", "ret_63d", "momentum_12_1", "rsi_14", "rsi_5",
            "ma_20", "ma_50", "ma_200", "high_52w", "range_20d", "vol_20d", "vol_60d", "volume_1d", "volume_5d",
            "down_volume_10d", "roic", "profit_stability", "gross_profitability", "sue", "earnings_yield", "log_cap"]
DESCRIPTION = "LightGBM (average of 5 models) on 25 price, volume and fundamental factors, trained on the rank of the next 7 trading days' return within the universe"
MODEL_SHA256 = "d88946f8f881a2750bb954957bc07e03119a85b918aa685e5b8a5ab2586ae411"   # 2026-11-22 训练，数据到 2026-11-10
TRAINED_THROUGH = date(2026, 11, 10)      # 训练见过这天及以前的评级日：这些日子的成绩不算数（quantlab/sweetvaluelab/scores.py）


def score(x: pd.DataFrame) -> tuple[pd.Series, dict[int, str]]:
    """x：一个评级日的因子表，行索引 sid，只含 in_universe 的行。返回 (分数, 原因)；分数越大，未来 7 天越可能排在前面。"""
    return _trained.score(x, VERSION, FEATURES, MODEL_SHA256)
