# ---------------------------------------------------------------------------------------------------------------------
# 和网站（sweetvaluelab）之间的约定：评级的输出格式（契约 K8）。
#
# 这个文件是 legends/qc-lab/quantconnect/04_stock_grades/grades.py 的原样复制。分隔线以下的代码一个字都不许改：
# 网站按同样的规则校验我们发布的内容，改这里等于出一个新的 schema 版本，要先和网站那边约定，
# 再走契约变更流程（docs/milestones/README.md 第 6 节）。tests/m0_core/test_grades_contract.py 守着它。
# ---------------------------------------------------------------------------------------------------------------------
"""The output contract: scores -> S/A/B/C/D, and the JSON pushed to sweetvaluelab.

The contract never changes with the model. A new model changes `model_version` only;
a change here is a new schema version and has to be agreed with the site first.

Schema 1 (v0, 2026-10-30): five equal groups, floor((rank - 1) * 5 / n).
Schema 2 (v1, 2026-10-31; docs/sweetvaluelab_grades_schema_2.md): S 10 / A 20 / B 40 / C 20 / D 10. With i = rank - 1,
the grade index is the number of cuts c in GRADE_CUTS with 10 * i >= 10 * c * n (integers, no float edge cases); the
payload carries `grade_cuts` so the site checks against them. Same rule as the research's ruler.assign_grades.

Optional `role` (2026-10-31, any schema; the site ignores it until it supports it): "primary" = the site shows this
model from now on, "shadow" = a challenger stored beside it and never shown, "test" = a test push. A model switch is
then a push, not a change on the site (Allen: two internal systems should not both change code for a new model).

Pure Python + pandas, no AlgorithmImports, so it can be tested off QC.
"""
import math
from datetime import datetime, timezone

import pandas as pd

SCHEMA_VERSION = 1                  # default; main.py passes the schema it pushes
SCHEMAS = (1, 2)
GRADE_CUTS = (0.1, 0.3, 0.7, 0.9)   # schema 2
CUT_TENTHS = (1, 3, 7, 9)           # the same cuts in tenths, for integer arithmetic
GRADES = ("S", "A", "B", "C", "D")
ROLES = ("primary", "shadow", "test")
REASONS = ("not_found",       # the ticker has no Morningstar fundamentals in QC that day
           "missing_data")    # found, but the model lacks an input it needs


def grade_index(i, n, schema=SCHEMA_VERSION):
    """0 = S .. 4 = D for the (i + 1)-th best of n graded."""
    if schema == 1:
        return math.floor(i * 5 / n)
    return sum(10 * i >= c * n for c in CUT_TENTHS)


def assign(scores, schema=SCHEMA_VERSION):
    """scores: Series ticker -> score (higher is better; NaN = cannot grade).

    Returns a DataFrame indexed by ticker with rank (1 = best), percentile (100 = best,
    0 = worst, one decimal) and grade, for the gradable tickers only. Ties are broken by
    ticker so the same scores always give the same ranks. The grade of each rank follows
    `schema` (grade_index; module docstring).
    """
    if schema not in SCHEMAS:
        raise ValueError(f"schema {schema}: one of {SCHEMAS}")
    s = scores.dropna().astype(float)
    order = sorted(s.index, key=lambda t: (-s[t], t))
    n = len(order)
    rows = []
    for i, t in enumerate(order):
        rank = i + 1
        pct = 100.0 if n == 1 else round(100.0 * (n - rank) / (n - 1), 1)
        rows.append((t, rank, pct, GRADES[grade_index(i, n, schema)]))
    return pd.DataFrame(rows, columns=["ticker", "rank", "percentile", "grade"]).set_index("ticker")


def payload(as_of, data_through, model_version, universe_name, tickers, graded, reasons, generated_at=None,
            schema=SCHEMA_VERSION, role=None):
    """The JSON body (as a dict) for one day.

    tickers: every ticker in the input universe, in any order.
    graded: assign()'s output. reasons: ticker -> one of REASONS for each ungraded ticker.
    role: None (no field) or one of ROLES.
    """
    if role is not None and role not in ROLES:
        raise ValueError(f"role {role!r}: one of {ROLES}")
    rows, counts = [], {g: 0 for g in GRADES}
    for t in sorted(set(tickers)):
        if t in graded.index:
            r = graded.loc[t]
            rows.append({"ticker": t, "grade": r["grade"], "rank": int(r["rank"]),
                         "percentile": float(r["percentile"])})
            counts[r["grade"]] += 1
        else:
            reason = reasons.get(t, "missing_data")
            if reason not in REASONS:
                raise ValueError(f"unknown reason {reason!r} for {t}")
            rows.append({"ticker": t, "grade": None, "rank": None, "percentile": None, "reason": reason})
    counts["ungraded"] = len(rows) - len(graded)
    body = {
        "schema_version": schema,
        "as_of": as_of.isoformat(),
        "data_through": data_through.isoformat(),
        "generated_at": (generated_at or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "model_version": model_version,
        **({"role": role} if role else {}),
        "universe": {"name": universe_name, "size": len(rows)},
    }
    if schema == 2:
        body["grade_cuts"] = list(GRADE_CUTS)
    body["counts"] = counts
    body["grades"] = rows
    return body
