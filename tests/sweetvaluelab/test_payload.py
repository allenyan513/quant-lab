"""内容的格式和哈希：生成的内容走的是和网站约定的那一套。

旧的 legends/qc-lab/tests/test_payload.py 测的是"从 QC 日志重建内容"（rebuild、BATCH| 的解析），那部分不要了。
留下来的是对内容本身的断言：各档数量、grade_cuts、代码排序、哈希不看 generated_at 和键的顺序。
哈希和网站算法的对照（用 node 跑网站那份）已经在 tests/sweetvaluelab/test_contract.py，这里只确认 publish 用的就是那份。
"""
from datetime import UTC, datetime

import pandas as pd

from quantlab.sweetvaluelab import publish as publish_mod
from quantlab.sweetvaluelab.contracts import payload as contract_payload
from quantlab.sweetvaluelab.daily import grade_day

from .conftest import D, fake_model


def _features(n=250, missing=("YYY", "ZZZ")):
    """n 只按名次打分的股票（T001 最好），外加几只没有因子的。"""
    sym = [f"T{i:03d}" for i in range(1, n + 1)] + list(missing)
    return pd.DataFrame({"sid": range(1, len(sym) + 1), "symbol": sym, "in_universe": True,
                         "roic": [float(n - i) for i in range(n)] + [None] * len(missing)})


def _body(**kw):
    return grade_day(_features(), fake_model("v1"), D, D, role="primary",
                     generated_at=datetime(2026, 11, 3, 13, 20, tzinfo=UTC), **kw)


def test_counts_and_cuts_follow_schema_2():
    body = _body()
    assert body["role"] == "primary"
    assert body["counts"] == {"S": 25, "A": 50, "B": 100, "C": 50, "D": 25, "ungraded": 2}
    assert body["grade_cuts"] == [0.1, 0.3, 0.7, 0.9]
    assert [r["ticker"] for r in body["grades"]] == sorted(r["ticker"] for r in body["grades"])


def test_hash_ignores_generated_at_and_key_order():
    body = _body()
    other = dict(reversed(list(body.items())), generated_at="2030-01-01T00:00:00Z")
    assert publish_mod.payload_hash(other) == publish_mod.payload_hash(body)


def test_publish_uses_the_contract_functions():
    """哈希和写法是和网站的约定（quantlab/sweetvaluelab/contracts/payload.py），publish 不能有自己的一份。"""
    assert publish_mod.payload_hash is contract_payload.payload_hash
    assert publish_mod.to_text is contract_payload.to_text
