"""Comparison report of two publications: when taking over production, answers "how far is v4 from the QC-era v2".

store.crosstab and store.agreement need both sides on the same day; this relaxes it to any two publications
(date, model version), possibly on different dates. Everything is computed from grades_rows; no data store needed.
"""
from datetime import date

import pandas as pd

from . import store

GRADES = ("S", "A", "B", "C", "D")
KEYS = (*GRADES, None)                  # None = ungraded
LIST_UNIVERSE = 50                      # tickers on one side only: how many to list for each
LIST_MOVERS = 30

HOW_TO_READ = (
    "How to read: the two sides use different data sources (QC's Morningstar and FMP), so results won't match. "
    "Roughly expect universe overlap above 85%, same grade above 50%, rank correlation above 0.7. Clearly below that, "
    "first suspect mismatched ticker formats or a wrong feature definition, not \"that's just the data\".")


def parse_key(text: str) -> tuple[date, str]:
    """"v2@2026-11-04" -> (date(2026, 11, 4), "v2")。"""
    version, _, day = text.partition("@")
    if not version or not day:
        raise ValueError(f"{text!r}: write it as version@date, e.g. v2@2026-11-04")
    return date.fromisoformat(day), version


def compare(conn, a: tuple[date, str], b: tuple[date, str]) -> dict:
    """Comparison of two publications (date, model version). Returns:
         a, b: each side's {as_of, model_version, size, graded}
         universe: count in a, count in b, count in both, overlap (both / the smaller side), only in a, only in b
                   (first 50 of each)
         graded: how many are graded on both sides
         same_grade: share in the same grade among those graded on both; within_one: share within one grade
         rank_corr: rank correlation among those graded on both (inputs are ranks, so it is a rank correlation)
         crosstab: {(grade in a, grade in b): count}, 6 x 6 (including ungraded)
         movers: those falling from S or A to C or D (down) and the reverse (up), first 30 of each
       Raises ValueError if either side was never published."""
    rows = {}
    for side, (day, version) in (("a", a), ("b", b)):
        got = store.rows_of(conn, day, version)
        if not got:
            raise ValueError(f"{version}@{day} was never published")
        rows[side] = got
    ra, rb = rows["a"], rows["b"]
    both = sorted(set(ra) & set(rb))
    only_a, only_b = sorted(set(ra) - set(rb)), sorted(set(rb) - set(ra))
    cross = {(ga, gb): 0 for ga in KEYS for gb in KEYS}
    for t in both:
        cross[(ra[t]["grade"], rb[t]["grade"])] += 1
    graded = [t for t in both if ra[t]["grade"] and rb[t]["grade"]]
    idx = {g: i for i, g in enumerate(GRADES)}
    gap = [abs(idx[ra[t]["grade"]] - idx[rb[t]["grade"]]) for t in graded]
    corr = None
    if len(graded) >= 3:
        ranks = pd.DataFrame({"a": [ra[t]["rank"] for t in graded], "b": [rb[t]["rank"] for t in graded]}, dtype=float)
        corr = float(ranks["a"].corr(ranks["b"])) if ranks["a"].std() > 0 and ranks["b"].std() > 0 else None
    down = [t for t in graded if ra[t]["grade"] in ("S", "A") and rb[t]["grade"] in ("C", "D")]
    up = [t for t in graded if ra[t]["grade"] in ("C", "D") and rb[t]["grade"] in ("S", "A")]

    def side(key, r):
        return {"as_of": key[0], "model_version": key[1], "size": len(r), "graded": sum(1 for x in r.values() if x["grade"])}

    return {
        "a": side(a, ra), "b": side(b, rb),
        "universe": {"a": len(ra), "b": len(rb), "both": len(both),
                     "overlap": len(both) / min(len(ra), len(rb)),
                     "only_a": only_a[:LIST_UNIVERSE], "only_b": only_b[:LIST_UNIVERSE],
                     "only_a_n": len(only_a), "only_b_n": len(only_b)},
        "graded": len(graded),
        "same_grade": sum(g == 0 for g in gap) / len(gap) if gap else None,
        "within_one": sum(g <= 1 for g in gap) / len(gap) if gap else None,
        "rank_corr": corr,
        "crosstab": cross,
        "movers": {"down": down[:LIST_MOVERS], "up": up[:LIST_MOVERS], "down_n": len(down), "up_n": len(up)},
    }


def _pct(v):
    return "—" if v is None else f"{v:.1%}"


def render(report: dict) -> str:
    """Plain-text report to paste into a PR or an email."""
    a, b, u = report["a"], report["b"], report["universe"]
    name_a, name_b = f"{a['model_version']}@{a['as_of']}", f"{b['model_version']}@{b['as_of']}"
    lines = [f"Grade comparison: A = {name_a}, B = {name_b}", "", HOW_TO_READ, "",
             f"Universe: A {u['a']} (graded {a['graded']}), B {u['b']} (graded {b['graded']}), "
             f"both {u['both']}, overlap {_pct(u['overlap'])}",
             f"Graded on both: {report['graded']}; same grade {_pct(report['same_grade'])}; "
             f"within one grade {_pct(report['within_one'])}; rank correlation "
             + ("—" if report["rank_corr"] is None else f"{report['rank_corr']:.3f}"),
             "", "Grade crosstab (rows = A, columns = B, - = ungraded):",
             "      " + "".join(f"{(g or '-'):>7}" for g in KEYS)]
    for ga in KEYS:
        lines.append(f"{(ga or '-'):>6}" + "".join(f"{report['crosstab'][(ga, gb)]:>7}" for gb in KEYS))
    m = report["movers"]
    lines += ["", f"From S/A down to C/D: {m['down_n']}" + (f" (first {LIST_MOVERS}): " if m["down"] else "")
              + " ".join(m["down"]),
              f"From C/D up to S/A: {m['up_n']}" + (f" (first {LIST_MOVERS}): " if m["up"] else "") + " ".join(m["up"]),
              f"Only in A: {u['only_a_n']} " + " ".join(u["only_a"]),
              f"Only in B: {u['only_b_n']} " + " ".join(u["only_b"])]
    return "\n".join(lines) + "\n"
