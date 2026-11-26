"""Canonical form and hash of grade content. Matches the website's algorithm; part of the contract with the website.

Three functions moved verbatim from legends/qc-lab/qclab/grades/payload.py. _canonical must match the website's
canonical() (quant-trading services/api/src/data/grades/payload.ts) character for character, so both sides get the
same hash. tests/core/test_grades_contract.py has a cross-check that runs the website's version with node.
"""
import hashlib
import json
import math


def _canonical(v):
    """JSON with sorted keys, numbers written the JavaScript way."""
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
            return "null"                                   # JSON.stringify(NaN) is "null"
        return str(int(v)) if v.is_integer() else repr(v)   # 100.0 -> "100", as in JavaScript; repr is the shortest form
    raise TypeError(f"type not representable in JSON: {type(v).__name__}")


def payload_hash(body):
    """sha256 of the canonical JSON without generated_at: recomputing the same day gives the same result."""
    rest = {k: v for k, v in body.items() if k != "generated_at"}
    return hashlib.sha256(_canonical(rest).encode()).hexdigest()


def to_text(body):
    """Form used for storage and responses: compact JSON, keys in the order grades.py produced them."""
    return json.dumps(body, separators=(",", ":"), ensure_ascii=False)
