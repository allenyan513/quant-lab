"""生成一天的评级：因子表的一天 → 模型打分 → 分档 → schema 2 的内容；发布前的检查。

两个函数都是纯函数：不碰数据库、不碰文件、不看时间（generated_at 除外，可以传进来）。
输入的因子表已经带了对外写法的代码（features.symbol），所以这里不读数据仓库、不做代码转换。
同分的排序在 contract.assign 里：按代码字母序，和旧系统、和网站的校验一致。
"""
from datetime import date, datetime
from types import ModuleType

import pandas as pd

from quantlab.contracts.errors import GradeError
from quantlab.sweetvaluelab import products as registry
from quantlab.sweetvaluelab.contracts import grades as contract

# validate 的阈值。改它们不影响已经发布的内容，只影响以后哪一天会被拦下来
MIN_UNIVERSE = 1_500             # 股票池至少这么大（真实的 us_top3000_adv1m 在 2,000–2,800 之间）
MAX_UNIVERSE = 3_500
MIN_GRADED_SHARE = 0.6           # 股票池里至少 60% 评上了级
MIN_FEATURE_COVERAGE = 0.7       # 模型用到的每个因子，股票池里至少 70% 有值（真实数据上都在 95% 以上，2026-11-22 量的）。
                                 # 短期模型每只都打分、树自己处理缺的值：因子大面积缺失时它照样给出排名，只能在这里拦
MAX_DAILY_CHANGED = 0.4          # 和同一模型上一个评级日相比，换档的不超过 40%
# 各策略的上限在登记表里（quantlab/sweetvaluelab/products.py）
MAX_DAILY_CHANGED_BY_PRODUCT = {p.key: p.max_daily_changed for p in registry.PRODUCTS.values()}


def grade_day(features: pd.DataFrame, model: ModuleType, as_of: date, data_through: date,
              role: str | None = None, generated_at: datetime | None = None) -> dict:
    """features：features 表里 as_of 这一天的行（行索引 sid，或者有 sid 列；含 symbol 和 in_universe）。
    取 in_universe 的行 → model.score → 把 sid 换成 symbol → contract.assign → contract.payload。
    返回 schema 2 的内容（dict）。股票池为空、代码为空或重复、缺因子列、模型给了约定之外的原因：抛 GradeError。"""
    x = features.set_index("sid") if "sid" in features.columns else features
    if "date" in x.columns:
        days = set(pd.to_datetime(x["date"]).dt.date)
        if days != {as_of}:
            raise GradeError(f"{as_of}：因子表里的日期是 {sorted(days)[:5]}，不是这一天")
    x = x[x["in_universe"].fillna(False).astype(bool)]
    if x.empty:
        raise GradeError(f"{as_of}：股票池是空的")
    if x.index.duplicated().any():
        raise GradeError(f"{as_of}：sid 重复 {sorted(x.index[x.index.duplicated()].unique())[:10]}")
    symbol = x["symbol"]
    if symbol.isna().any() or symbol.duplicated().any():
        bad = sorted(symbol[symbol.duplicated(keep=False)].dropna().unique())
        raise GradeError(f"{as_of}：代码为空（{int(symbol.isna().sum())} 只）或重复 {bad[:10]}")
    missing = [c for c in model.FEATURES if c not in x.columns]
    if missing:
        raise GradeError(f"{model.VERSION} 需要的因子不在因子表里：{missing}")
    cover = x[list(model.FEATURES)].notna().mean()
    thin = cover[cover < MIN_FEATURE_COVERAGE]
    if len(thin):
        raise GradeError(f"{model.VERSION} 用的因子在股票池里有值的太少（下限 {MIN_FEATURE_COVERAGE:.0%}）："
                         + "，".join(f"{c} {v:.0%}" for c, v in thin.items()))

    scores, reasons = model.score(x)                                   # 行索引 sid
    stray = set(scores.index) - set(x.index) | set(reasons) - set(x.index)
    if stray:
        raise GradeError(f"{model.VERSION} 给了股票池以外的 sid：{sorted(stray)[:10]}")
    bad_reason = set(reasons.values()) - set(contract.REASONS)
    if bad_reason:
        raise GradeError(f"{model.VERSION} 给出了约定之外的原因：{sorted(bad_reason)}，只能是 {contract.REASONS}")
    scores = scores.dropna()
    by_symbol = pd.Series(scores.to_numpy(dtype="float64"), index=symbol.loc[scores.index].to_numpy())
    graded = contract.assign(by_symbol, schema=model.SCHEMA)          # 换成代码再排：同分按代码字母序
    return contract.payload(as_of, data_through, model.VERSION, model.UNIVERSE, list(symbol), graded,
                            {symbol[sid]: r for sid, r in reasons.items() if sid not in scores.index},
                            generated_at=generated_at, schema=model.SCHEMA, role=role)


def expected_counts(n: int, schema: int) -> dict[str, int]:
    """n 只评上了级时每一档应该有几只：用和 contract.assign 同一个整数算法（grade_index）。"""
    out = {g: 0 for g in contract.GRADES}
    for i in range(n):
        out[contract.GRADES[contract.grade_index(i, n, schema)]] += 1
    return out


def validate(body: dict, previous: dict | None = None, max_changed: float = MAX_DAILY_CHANGED) -> list[str]:
    """发布前的检查。返回问题列表，空 = 通过。previous：同一个模型上一个评级日已发布的内容（没有就不比换档）。
    max_changed：换档比例的上限；各产品的取值在 MAX_DAILY_CHANGED_BY_PRODUCT（run_model 按产品传）。"""
    problems = []
    counts = body["counts"]
    n = sum(counts[g] for g in contract.GRADES)
    size = body["universe"]["size"]
    if not MIN_UNIVERSE <= size <= MAX_UNIVERSE:
        problems.append(f"股票池大小 {size} 不在 {MIN_UNIVERSE}–{MAX_UNIVERSE} 之间")
    if n < MIN_GRADED_SHARE * size:
        problems.append(f"只有 {n} / {size} 只评上了级（至少要 {MIN_GRADED_SHARE:.0%}）")
    rows = body["grades"]
    tickers = [g["ticker"] for g in rows]
    if len(set(tickers)) != len(tickers):
        problems.append("代码有重复")
    if len(rows) != size:
        problems.append(f"内容里有 {len(rows)} 行，股票池大小却写的是 {size}")
    in_rows = {g: sum(r["grade"] == g for r in rows) for g in contract.GRADES}
    if in_rows != {g: counts[g] for g in contract.GRADES} or counts.get("ungraded") != size - n:
        problems.append(f"各档数量 {counts} 和内容里的行对不上 {in_rows}")
    schema = body["schema_version"]
    if schema == 2 and body.get("grade_cuts") != list(contract.GRADE_CUTS):
        problems.append(f"grade_cuts {body.get('grade_cuts')} 不是约定的 {list(contract.GRADE_CUTS)}")
    want = expected_counts(n, schema)
    got = {g: counts[g] for g in contract.GRADES}
    if want != got:
        problems.append(f"各档数量 {got} 和按比例应有的 {want} 不一致")
    if previous is not None:
        before = {g["ticker"]: g["grade"] for g in previous["grades"] if g["grade"]}
        both = [g for g in rows if g["grade"] and g["ticker"] in before]
        changed = sum(g["grade"] != before[g["ticker"]] for g in both) / max(len(both), 1)
        if changed > max_changed:
            problems.append(f"和上一个评级日（{previous['as_of']}）相比 {changed:.0%} 的股票换了档"
                            f"（上限 {max_changed:.0%}）")
    return problems
