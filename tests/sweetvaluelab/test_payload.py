"""Content format and hash: generated content goes through the code agreed with the website.

The old legends/qc-lab/tests/test_payload.py tested "rebuilding content from QC logs" (rebuild, parsing BATCH|); that
part is gone. What remains are assertions on the content itself: counts per grade, grade_cuts, ticker order, and a
hash that ignores generated_at and key order. The cross-check of the hash against the website's algorithm (running
the website's version with node) is in tests/sweetvaluelab/test_contract.py; here we only confirm publish uses it.
"""
from datetime import UTC, datetime

import pandas as pd

from quantlab.sweetvaluelab import publish as publish_mod
from quantlab.sweetvaluelab.contracts import payload as contract_payload
from quantlab.sweetvaluelab.daily import grade_day

from .conftest import D, fake_model


def _features(n=250, missing=("YYY", "ZZZ")):
    """n stocks scored by rank (T001 best), plus a few with no features."""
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
    """The hash and canonical form are the contract with the website (quantlab/sweetvaluelab/contracts/payload.py);
    publish must not have its own copy."""
    assert publish_mod.payload_hash is contract_payload.payload_hash
    assert publish_mod.to_text is contract_payload.to_text
