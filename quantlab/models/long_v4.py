"""模型 v4：线上旧主模型 v2 的定义，数据换成 FMP（决定 D1）。新平台上是影子模型（Allen 2026-11-19：
FMP 数据上 v4 没过合格线，v5 过线，主模型改用 v5）。

旧定义见 legends/qc-lab/quantconnect/04_stock_grades/model_v2.py：
- ROIC 和盈利收益率各自在当天股票池里排成百分位（只在有这个因子的公司里排，并列取平均）。
- 分数 = 公司有的那几个百分位的平均。
- **没有 ROIC 的不评级**（missing_data）。
旧代码里"财报在评级日之后才公布 = 两个因子都算作未知"那一条，新数据是时点正确的，不再需要（见
quantlab/factors/registry.py 的说明）。
"""
import pandas as pd

VERSION = "v4"
PRODUCT = "grades"
SCHEMA = 2
UNIVERSE = "us_top3000_adv1m"
FEATURES = ["roic", "earnings_yield"]
DESCRIPTION = "ROIC and earnings yield, each ranked as a percentile within the day's universe, equally weighted; no ROIC = not graded. The v2 definition on FMP data"


def score(x: pd.DataFrame) -> tuple[pd.Series, dict[int, str]]:
    """x：一个评级日的因子表，行索引 sid，只含 in_universe 的行。返回 (分数, 原因)。纯函数。"""
    f = x[FEATURES].astype("float64")
    pct = f.rank(pct=True)                                  # 只在有这个因子的公司里排；并列取平均
    scores = pct.mean(axis=1).where(f["roic"].notna())      # 有哪个算哪个的平均，但必须有 ROIC
    scores = scores.rename("score")
    return scores, {sid: "missing_data" for sid in scores.index[scores.isna()]}
