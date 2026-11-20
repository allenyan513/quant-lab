"""两次发布的对比报告：接管线上时回答"v4 和 QC 时期的 v2 差多少"（M4 文档第 9 节）。

store.crosstab、store.agreement 要求两边是同一天；这里放宽成任意两次发布（日期, 模型版本），可以是不同的日期。
全部从 grades_rows 算，不需要数据仓库。
"""
from datetime import date

import pandas as pd

from . import store

GRADES = ("S", "A", "B", "C", "D")
KEYS = (*GRADES, None)                  # None = 没评上级
LIST_UNIVERSE = 50                      # 只在一边的代码，各列前多少个
LIST_MOVERS = 30

HOW_TO_READ = (
    "怎么读：两边的数据源不同（QC 的 Morningstar 和 FMP），结果不会一样。大致的预期是股票池重合 85% 以上、"
    "同档 50% 以上、名次相关 0.7 以上。明显低于这些，先怀疑代码写法没对上或因子口径有错，而不是\"数据就是这样\"。")


def parse_key(text: str) -> tuple[date, str]:
    """"v2@2026-11-04" -> (date(2026, 11, 4), "v2")。"""
    version, _, day = text.partition("@")
    if not version or not day:
        raise ValueError(f"{text!r}：写成 模型版本@日期，例如 v2@2026-11-04")
    return date.fromisoformat(day), version


def compare(conn, a: tuple[date, str], b: tuple[date, str]) -> dict:
    """两次发布（日期, 模型版本）的对比。返回：
         a、b：两边的 {as_of, model_version, size, graded}
         universe：a 有几只、b 有几只、都有的几只、重合度（都有的 ÷ 较小的一边）、只在 a 的、只在 b 的（各列前 50 个）
         graded：两边都评上级的几只
         same_grade：两边都评上的里面同档的比例；within_one：差一档以内的比例
         rank_corr：两边都评上的里面名次的相关系数（输入是名次，所以是秩相关）
         crosstab：{(a 的档, b 的档): 只数}，6 × 6（加未评级）
         movers：从 S 或 A 掉到 C 或 D 的（down）和反过来的（up），各列前 30 个
       哪一边没发布过抛 ValueError。"""
    rows = {}
    for side, (day, version) in (("a", a), ("b", b)):
        got = store.rows_of(conn, day, version)
        if not got:
            raise ValueError(f"{version}@{day} 没有发布过")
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
    """中文的纯文本报告，可以贴进 PR 或邮件。"""
    a, b, u = report["a"], report["b"], report["universe"]
    name_a, name_b = f"{a['model_version']}@{a['as_of']}", f"{b['model_version']}@{b['as_of']}"
    lines = [f"评级对比：A = {name_a}，B = {name_b}", "", HOW_TO_READ, "",
             f"股票池：A {u['a']} 只（评上级 {a['graded']}），B {u['b']} 只（评上级 {b['graded']}），"
             f"都有 {u['both']} 只，重合度 {_pct(u['overlap'])}",
             f"两边都评上级：{report['graded']} 只；同档 {_pct(report['same_grade'])}；"
             f"差一档以内 {_pct(report['within_one'])}；名次相关 "
             + ("—" if report["rank_corr"] is None else f"{report['rank_corr']:.3f}"),
             "", "档位交叉表（行 = A，列 = B，- = 未评级）：",
             "      " + "".join(f"{(g or '-'):>7}" for g in KEYS)]
    for ga in KEYS:
        lines.append(f"{(ga or '-'):>6}" + "".join(f"{report['crosstab'][(ga, gb)]:>7}" for gb in KEYS))
    m = report["movers"]
    lines += ["", f"从 S/A 掉到 C/D：{m['down_n']} 只" + (f"（前 {LIST_MOVERS} 个）：" if m["down"] else "")
              + " ".join(m["down"]),
              f"从 C/D 升到 S/A：{m['up_n']} 只" + (f"（前 {LIST_MOVERS} 个）：" if m["up"] else "") + " ".join(m["up"]),
              f"只在 A：{u['only_a_n']} 只 " + " ".join(u["only_a"]),
              f"只在 B：{u['only_b_n']} 只 " + " ".join(u["only_b"])]
    return "\n".join(lines) + "\n"
