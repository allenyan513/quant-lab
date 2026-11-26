"""The contract with the website: grade output format (quantlab/sweetvaluelab/contracts/grades.py) and content hash
(quantlab/sweetvaluelab/contracts/payload.py).

Both files are aligned with the website and must not change. The assertions here come from the contract itself
(legends/qc-lab/docs/sweetvaluelab_grades_schema_2.md) and the old project's tests; before changing code to make a
test pass, think hard about whether you are changing the contract.
"""
import json
import shutil
import subprocess
from datetime import UTC, date, datetime
from pathlib import Path

import pandas as pd
import pytest

from quantlab.core.settings import REPO
from quantlab.sweetvaluelab.contracts import grades as contract
from quantlab.sweetvaluelab.contracts import payload

D = date(2026, 11, 3)
LEGACY = REPO / "legends/qc-lab/quantconnect/04_stock_grades/grades.py"


def body(n=250, role="primary"):
    ranks = {f"T{i:03d}": i for i in range(1, n + 1)}
    reasons = {"ZZZ": "not_found", "YYY": "missing_data"}
    graded = contract.assign(pd.Series({t: -float(r) for t, r in ranks.items()}, dtype=float), schema=2)
    return contract.payload(D, date(2026, 11, 2), "v4", "us_top3000_adv1m", list(ranks) + list(reasons), graded, reasons,
                            generated_at=datetime(2026, 11, 3, 13, 20, tzinfo=UTC), schema=2, role=role)


def test_the_copy_is_identical_to_the_original():
    """When legends/ is present: byte for byte the same as the old project's file, apart from the added header
    note."""
    if not LEGACY.exists():
        pytest.skip("no legends/ (only available locally)")
    ours = Path(contract.__file__).read_text()
    assert ours.endswith(LEGACY.read_text())
    head = ours[: -len(LEGACY.read_text())]
    assert all(line.startswith("#") for line in head.splitlines())


def test_constants():
    assert contract.GRADE_CUTS == (0.1, 0.3, 0.7, 0.9) and contract.GRADES == ("S", "A", "B", "C", "D")
    assert contract.REASONS == ("not_found", "missing_data") and contract.ROLES == ("primary", "shadow", "test")
    assert contract.SCHEMAS == (1, 2)


@pytest.mark.parametrize("n, counts", [
    (250, [25, 50, 100, 50, 25]),
    (10, [1, 2, 4, 2, 1]),
    (2291, [230, 458, 916, 458, 229]),
    (7, [1, 2, 2, 2, 0]),
    (1, [1, 0, 0, 0, 0]),
])
def test_schema_2_grade_rule(n, counts):
    """Rank i (from 0) of n: grade = (10i >= n) + (10i >= 3n) + (10i >= 7n) + (10i >= 9n)."""
    grades = [contract.grade_index(i, n, 2) for i in range(n)]
    assert [grades.count(g) for g in range(5)] == counts
    assert grades == sorted(grades)


def test_assign_ranks_and_breaks_ties_by_ticker():
    scores = pd.Series({"BBB": 1.0, "AAA": 1.0, "CCC": 2.0, "DDD": float("nan")})
    got = contract.assign(scores, schema=2)
    assert got.index.tolist() == ["CCC", "AAA", "BBB"] and got["rank"].tolist() == [1, 2, 3]
    assert got["percentile"].tolist() == [100.0, 50.0, 0.0]
    assert "DDD" not in got.index


def test_payload_shape():
    b = body()
    assert list(b) == ["schema_version", "as_of", "data_through", "generated_at", "model_version", "role", "universe",
                       "grade_cuts", "counts", "grades"]
    assert b["counts"] == {"S": 25, "A": 50, "B": 100, "C": 50, "D": 25, "ungraded": 2}
    assert b["universe"] == {"name": "us_top3000_adv1m", "size": 252} and b["grade_cuts"] == [0.1, 0.3, 0.7, 0.9]
    assert b["generated_at"] == "2026-11-03T13:20:00Z"
    assert [r["ticker"] for r in b["grades"]] == sorted(r["ticker"] for r in b["grades"])
    assert b["grades"][0] == {"ticker": "T001", "grade": "S", "rank": 1, "percentile": 100.0}
    assert b["grades"][-1] == {"ticker": "ZZZ", "grade": None, "rank": None, "percentile": None, "reason": "not_found"}
    assert "role" not in body(role=None)


def test_payload_refuses_unknown_reason_and_role():
    graded = contract.assign(pd.Series({"A": 1.0}), schema=2)
    with pytest.raises(ValueError, match="unknown reason"):
        contract.payload(D, D, "v4", "u", ["A", "B"], graded, {"B": "no_signal"}, schema=2)
    with pytest.raises(ValueError, match="role"):
        contract.payload(D, D, "v4", "u", ["A"], graded, {}, schema=2, role="live")


def test_hash_ignores_generated_at_and_key_order():
    b = body()
    other = dict(reversed(list(b.items())), generated_at="2030-01-01T00:00:00Z")
    assert payload.payload_hash(other) == payload.payload_hash(b)
    assert payload.payload_hash(body(role="shadow")) != payload.payload_hash(b)


def test_canonical_numbers_follow_javascript():
    assert payload._canonical({"b": [100.0, 0.0, 46.9, 1], "a": None, "c": "é"}) == '{"a":null,"b":[100,0,46.9,1],"c":"é"}'
    assert payload._canonical({"x": float("nan"), "y": True}) == '{"x":null,"y":true}'


def test_to_text_is_compact_and_keeps_key_order():
    text = payload.to_text(body(3))
    assert text.startswith('{"schema_version":2,"as_of":"2026-11-03",') and ", " not in text
    assert json.loads(text) == body(3)


def test_hash_equals_the_sites_algorithm():
    """The same canonical() and sha256 as the website's (quant-trading services/api/src/data/grades/payload.ts),
    run with node."""
    if not shutil.which("node"):
        pytest.skip("no node")
    js = r"""
const { createHash } = require("crypto");
const isRec = (v) => typeof v === "object" && v !== null && !Array.isArray(v);
function canonical(v) {
  if (Array.isArray(v)) return `[${v.map(canonical).join(",")}]`;
  if (isRec(v)) return `{${Object.keys(v).sort().map((k) => `${JSON.stringify(k)}:${canonical(v[k])}`).join(",")}}`;
  return JSON.stringify(v) ?? "null";
}
const body = JSON.parse(require("fs").readFileSync(0, "utf8"));
const rest = Object.fromEntries(Object.entries(body).filter(([k]) => k !== "generated_at"));
process.stdout.write(createHash("sha256").update(canonical(rest)).digest("hex"));
"""
    b = body()
    out = subprocess.run(["node", "-e", js], input=json.dumps(b), capture_output=True, text=True, check=True)
    assert out.stdout == payload.payload_hash(b)
