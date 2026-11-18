"""评级内容的规范写法和哈希（契约 K8）。和网站的算法一致，属于和网站的约定。

从 legends/qc-lab/qclab/grades/payload.py 原样搬来的三个函数。_canonical 的写法必须和网站那边
（quant-trading services/api/src/data/grades/payload.ts 的 canonical()）逐字符一致，两边才会得到同一个哈希。
tests/m0_core/test_grades_contract.py 里有一个用 node 跑网站那份算法的对照测试。
"""
import hashlib
import json
import math


def _canonical(v):
    """键排过序的 JSON，数字按 JavaScript 的写法。"""
    if isinstance(v, dict):
        return "{" + ",".join(f"{json.dumps(k, ensure_ascii=False)}:{_canonical(v[k])}" for k in sorted(v)) + "}"
    if isinstance(v, (list, tuple)):
        return "[" + ",".join(_canonical(x) for x in v) + "]"
    if isinstance(v, bool) or v is None or isinstance(v, str):
        return json.dumps(v, ensure_ascii=False)
    if isinstance(v, int):
        return str(v)
    if isinstance(v, float):
        if not math.isfinite(v):
            return "null"                                   # JSON.stringify(NaN) 是 "null"
        return str(int(v)) if v.is_integer() else repr(v)   # 100.0 -> "100"，和 JavaScript 一样；repr 是最短写法
    raise TypeError(f"不是 JSON 能表示的类型：{type(v).__name__}")


def payload_hash(body):
    """去掉 generated_at 之后的规范 JSON 的 sha256：同一天重算一遍，得到的是同一个结果。"""
    rest = {k: v for k, v in body.items() if k != "generated_at"}
    return hashlib.sha256(_canonical(rest).encode()).hexdigest()


def to_text(body):
    """存储和对外返回的写法：紧凑的 JSON，键的顺序就是 grades.py 生成时的顺序。"""
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)
