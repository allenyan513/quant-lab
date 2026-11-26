"""模型 v5：线上旧影子模型 v3 的定义，数据换成 FMP（决定 D1）。新平台上是主模型（Allen 2026-11-19：
FMP 数据上 v5 过合格线、v4 没过）。

旧定义见 legends/qc-lab/quantconnect/04_stock_grades/model_v3.py：
- 先算 v4 的分数，按 schema 2 分档：S + A = 前 30%。
- 这 30% 里按利润稳定性（profit_stability）排百分位；没有这个因子的放中间（0.5）。
- 前 30% 的分数 = 1 + 这个百分位（v4 的分数最多是 1，所以它们整体仍排在其余的上面）；B、C、D 和 v4 逐只相同。

"前 30%"用的是和 contract.assign 一样的排法：分数从高到低，同分按代码（symbol）字母序；个数用和
grade_index 一样的整数算法。所以这 30% 正好是最终的 S 加 A 两档。
"""
import pandas as pd

from . import long_v4

VERSION = "v5"
PRODUCT = "grades"
SCHEMA = 2
UNIVERSE = "us_top3000_adv1m"
FEATURES = ["roic", "earnings_yield", "profit_stability"]
DESCRIPTION = "The top 30% of v4 (S and A) re-ranked by profit stability; B, C and D are exactly v4. The v3 definition on FMP data"
TOP_TENTHS = 3                     # 前 30%：schema 2 的 S（10%）加 A（20%）


def score(x: pd.DataFrame) -> tuple[pd.Series, dict[int, str]]:
    """x：一个评级日的因子表，行索引 sid，只含 in_universe 的行。返回 (分数, 原因)。纯函数。
    x 有 symbol 列时同分按代码排（和 contract.assign 一致）；没有就按 sid 排。"""
    base, reasons = long_v4.score(x)
    graded = base.dropna()
    key = x["symbol"].astype(str) if "symbol" in x.columns else pd.Series(x.index.astype(str), index=x.index)
    order = sorted(graded.index, key=lambda s: (-graded[s], key[s]))
    top = order[:_top_count(len(order))]
    stab = x.loc[top, "profit_stability"].astype("float64").rank(pct=True).fillna(0.5)   # 不知道的放中间
    out = base.copy()
    out.loc[top] = 1 + stab
    return out, reasons


def _top_count(n: int) -> int:
    """n 只评上级的里有多少只是 S 或 A：第 i 名（从 0 起）满足 10*i < 3*n 的个数（和 grade_index 同一个整数算法）。"""
    return sum(10 * i < TOP_TENTHS * n for i in range(n))
