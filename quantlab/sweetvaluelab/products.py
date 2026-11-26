"""交易策略（产品）的登记表：后台、流水线、截止检查、发布前的检查都读这一处（Allen 2026-11-22）。

一个"策略"= 一个产品：有自己的模型版本、每天发布的评级、研究和回测。数据集和因子库是所有策略共用的，不在这里。
**加一个策略**：在 PRODUCTS 里加一项，模型模块（quantlab/models/）的 PRODUCT 写它的 key；数据库里不用建表
（评级、角色、运行记录都按 product 这一列分）。后台的列表、导航会自己多出一项。

现在的策略都是"S 到 D 五档评级"这一种形式。以后有别的形式（直接给仓位、买卖信号）时再给 Product 加字段。
"""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Product:
    key: str                              # 数据库、接口里的 product
    title: str                            # 后台里显示的名字
    horizon: str                          # 这个策略的周期，一句话
    summary: str                          # 一句话说它评的是什么
    needs_primary: bool                   # True = 已经上线：每天必须有当前版本按时发布（没有就告警、流水线算失败）
    max_daily_changed: float              # 发布前的检查：和上一个评级日相比换档的比例上限
    v1_prefix: str | None = None          # 给网站的接口挂在哪；None = 还没对外
    studies: tuple[str, ...] = ()         # 研究登记的名字以这些开头的，算这个策略的研究
    algorithms: tuple[str, ...] = ()      # strategies/ 下属于这个策略的算法（回测用）
    # 版本的成绩（quantlab/sweetvaluelab/scores.py）：对答案的期限，交易日数，第一个是正式的；后面的是答案揭晓前的早期参考
    score_horizons: tuple[int, ...] = (7,)
    # 主指标：beat = S 档跑赢 SPY 的比例 − 全部（长期评级对网站的承诺）；spread = S 档 − D 档的平均收益
    main_metric: str = "spread"


PRODUCTS: dict[str, Product] = {p.key: p for p in (
    Product("grades", "Long-term grades", "12 months", "Grades S/A/B/C/D by how likely a stock is to beat SPY over the next 12 months", needs_primary=True,
            max_daily_changed=0.4, v1_prefix="/v1",
            studies=("single_factor", "long_model", "baseline", "ml_lgbm_", "lab_"),
            algorithms=("long_12m",), score_horizons=(252, 21, 63), main_metric="beat"),
    # 短期换得快：真实数据上最近一年每天换档的中位数 26%、最高 45%（2026-11-22 量的），所以上限是 60%。
    # 2026-11-25 对外：网站从 /v1/short 拉；要求每天按时发布，没发布截止检查会报
    Product("grades_short", "Short-term signal", "7 trading days", "Five buckets by where a stock's return over the next 7 trading days ranks among all stocks",
            needs_primary=True, max_daily_changed=0.6, v1_prefix="/v1/short", studies=("short_",), algorithms=("short_7d",),
            score_horizons=(7,), main_metric="spread"),
)}


def get(key: str) -> Product:
    try:
        return PRODUCTS[key]
    except KeyError:
        raise KeyError(f"No strategy {key!r}; known: {list(PRODUCTS)}") from None


def keys() -> tuple[str, ...]:
    return tuple(PRODUCTS)


def describe() -> list[dict]:
    """给后台的列表：每个策略一项（字段同 Product）。"""
    return [{**asdict(p), "studies": list(p.studies), "algorithms": list(p.algorithms),
             "score_horizons": list(p.score_horizons)} for p in PRODUCTS.values()]


def of_study(name: str) -> str | None:
    """一次研究（按登记的名字）属于哪个策略；都对不上就是 None（共用的研究）。"""
    for p in PRODUCTS.values():
        if any(name.startswith(prefix) for prefix in p.studies):
            return p.key
    return None
