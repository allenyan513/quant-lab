"""Generate one day of grades: one day of the feature table -> model scores -> grades -> schema 2 content; plus the
pre-publish checks.

Both functions are pure: no database, no files, no clock (except generated_at, which can be passed in).
The input feature table already carries the public ticker (features.symbol), so nothing here reads the data store or
converts tickers. Ties are ordered in contract.assign: alphabetically by ticker, matching the old system and the
website's checks.
"""
from datetime import date, datetime
from types import ModuleType

import pandas as pd

from quantlab.contracts.errors import GradeError
from quantlab.sweetvaluelab import products as registry
from quantlab.sweetvaluelab.contracts import grades as contract

# validate thresholds. Changing them does not affect published content, only which future days get stopped
MIN_UNIVERSE = 1_500             # universe at least this big (the real us_top3000_adv1m is 2,000-2,800)
MAX_UNIVERSE = 3_500
MIN_GRADED_SHARE = 0.6           # at least 60% of the universe graded
MIN_FEATURE_COVERAGE = 0.7       # every feature the model uses has a value for at least 70% of the universe (over 95%
                                 # on real data, measured 2026-11-22). The short model scores every stock and its trees
                                 # handle missing values: with features widely missing it still ranks, so only this
                                 # check can stop it
MAX_DAILY_CHANGED = 0.4          # at most 40% change grade vs the same model's previous grading day
# per-strategy caps live in the registry (quantlab/sweetvaluelab/products.py)
MAX_DAILY_CHANGED_BY_PRODUCT = {p.key: p.max_daily_changed for p in registry.PRODUCTS.values()}


def grade_day(features: pd.DataFrame, model: ModuleType, as_of: date, data_through: date,
              role: str | None = None, generated_at: datetime | None = None) -> dict:
    """features: the rows of the features table for as_of (indexed by sid, or with a sid column; has symbol and
    in_universe). Take the in_universe rows -> model.score -> map sid to symbol -> contract.assign -> contract.payload.
    Returns schema 2 content (dict). Raises GradeError on an empty universe, empty or duplicate tickers, missing
    feature columns, or a reason outside the contract."""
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

    scores, reasons = model.score(x)                                   # indexed by sid
    stray = set(scores.index) - set(x.index) | set(reasons) - set(x.index)
    if stray:
        raise GradeError(f"{model.VERSION} 给了股票池以外的 sid：{sorted(stray)[:10]}")
    bad_reason = set(reasons.values()) - set(contract.REASONS)
    if bad_reason:
        raise GradeError(f"{model.VERSION} 给出了约定之外的原因：{sorted(bad_reason)}，只能是 {contract.REASONS}")
    scores = scores.dropna()
    by_symbol = pd.Series(scores.to_numpy(dtype="float64"), index=symbol.loc[scores.index].to_numpy())
    graded = contract.assign(by_symbol, schema=model.SCHEMA)          # rank by ticker: ties go alphabetically
    return contract.payload(as_of, data_through, model.VERSION, model.UNIVERSE, list(symbol), graded,
                            {symbol[sid]: r for sid, r in reasons.items() if sid not in scores.index},
                            generated_at=generated_at, schema=model.SCHEMA, role=role)


def expected_counts(n: int, schema: int) -> dict[str, int]:
    """How many stocks each grade should have when n are graded: same integer algorithm as contract.assign
    (grade_index)."""
    out = {g: 0 for g in contract.GRADES}
    for i in range(n):
        out[contract.GRADES[contract.grade_index(i, n, schema)]] += 1
    return out


def validate(body: dict, previous: dict | None = None, max_changed: float = MAX_DAILY_CHANGED) -> list[str]:
    """Pre-publish checks. Returns a list of problems, empty = pass. previous: the same model's published content on
    the previous grading day (none: grade changes not compared).
    max_changed: cap on the share of grade changes; per-product values in MAX_DAILY_CHANGED_BY_PRODUCT (run_model
    passes the product's)."""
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
