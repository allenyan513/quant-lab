"""造金样本用的旧库：uv run python -m tests.grades.legacy.make_seed > tests/sweetvaluelab/legacy/seed.sql

写的是旧服务（迁移 001–004）的表结构：grades_models 有 qc_model、没有 product；job_runs 有 qc_project_id。
所有的 run_id、时间、发布序号都是固定的，所以同一份 seed.sql 装进两个库，两个服务看到的完全一样。
"""
import hashlib
import json
import uuid
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from quantlab.sweetvaluelab.contracts import grades as contract
from quantlab.sweetvaluelab.contracts.payload import payload_hash, to_text

TICKERS = [f"T{i:02d}" for i in range(1, 28)] + ["BRK.B"]
REASONS = {"ZZZ": "not_found", "YYY": "missing_data"}

MODELS = [("v1", "1", "ROIC"), ("v2", "2", "ROIC + earnings yield"), ("v3", "3", "v2 的前 30% 按利润稳定性重排")]
ROLES = [("primary", "v1", "2026-10-30", "2026-11-04", "allen", "first"), ("shadow", "v2", "2026-10-30", "2026-11-04", "allen", ""),
         ("primary", "v2", "2026-11-05", None, "allen", "#10 passed"), ("shadow", "v1", "2026-11-05", None, "allen", ""),
         ("shadow", "v3", "2026-11-10", None, "allen", "")]

# (as_of, model_version, role, status, error_kind, error)；status = published 的会发布，按出现的顺序取发布序号
RUNS = [
    ("2026-11-02", "v1", "primary", "published", None, None),
    ("2026-11-02", "v2", "shadow", "published", None, None),
    ("2026-11-03", "v1", "primary", "published", None, None),
    ("2026-11-03", "v2", "shadow", "published", None, None),
    ("2026-11-04", "v1", "primary", "failed", "node_busy", "no backtest node free by 22:15 EST"),
    ("2026-11-04", "v1", "primary", "published", None, None),
    ("2026-11-04", "v2", "shadow", "published", None, None),
    ("2026-11-05", "v2", "primary", "published", None, None),
    ("2026-11-05", "v1", "shadow", "published", None, None),
    ("2026-11-05", "v2", "primary", "duplicate", None, None),
    ("2026-11-10", "v2", "primary", "published", None, None),
    ("2026-11-10", "v1", "shadow", "published", None, None),
    ("2026-11-10", "v3", "shadow", "failed", "verify_mismatch", "ranks rebuilt from the log differ from the logged ranks"),
    ("2026-11-10", "v3", "shadow", "failed", "data_not_ready", "the backtest used the close of 2026-11-06, not 2026-11-07"),
    ("2026-11-10", "v3", "shadow", "published", None, None),
    ("2026-11-11", "v2", "primary", "published", None, None),
    ("2026-11-11", "v3", "shadow", "published", None, None),
    ("2026-11-11", "v3", "shadow", "conflict", None, "differs from the published run {first}"),
    ("2026-11-12", "v2-test", "test", "published", None, None),
    ("2026-11-12", "v2", "primary", "published", None, None),
    ("2026-11-13", "v2", "primary", "running", None, None),
    ("2026-11-16", "v2", "primary", "failed", "timeout", "backtest bt9 still running at 01:45 EST"),
    ("2026-11-26", "v2", "primary", "closed", None, None),
]


def _uuid(*parts):
    return uuid.UUID(hashlib.md5("|".join(map(str, parts)).encode()).hexdigest())


def _scores(as_of, version):
    base = version.removesuffix("-test")
    out = {}
    for t in TICKERS:
        h = int(hashlib.sha256(f"{as_of}|{base}|{t}".encode()).hexdigest()[:8], 16)
        out[t] = (h % 1000) / 10.0
    if base == "v3" and as_of == "2026-11-11":
        out["T01"] = 1000.0                   # 让 v3 当天的两次结果不一样（第二次是冲突）
    return pd.Series(out, dtype=float)


def body(as_of, version, role, attempt=1):
    d = date.fromisoformat(as_of)
    scores = _scores(as_of, version)
    if attempt > 1 and version == "v3" and as_of == "2026-11-11":
        scores["T01"] = -1000.0
    graded = contract.assign(scores, schema=2)
    return contract.payload(d, d - timedelta(days=2 if d.weekday() >= 2 else 4), version, "qc", TICKERS + list(REASONS),
                            graded, REASONS, generated_at=datetime(2026, 11, 1, 12, 0, tzinfo=UTC) + timedelta(days=d.day),
                            schema=2, role=role)


def q(v):
    if v is None:
        return "null"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, int):
        return str(v)
    return "'" + str(v).replace("'", "''") + "'"


def main():
    out = ["-- 金样本的旧库（tests/sweetvaluelab/legacy/make_seed.py 生成，不要手改）。旧服务的表结构（迁移 001–004）。"]
    for v, qc, desc in MODELS:
        out.append(f"insert into grades_models (model_version, qc_model, schema_version, universe, description, created_at) "
                   f"values ({q(v)}, {q(qc)}, 2, 'qc', {q(desc)}, '2026-10-30 12:00:00+00');")
    for i, (role, v, first, last, by, note) in enumerate(ROLES):
        out.append("insert into grades_role_assignments (role, model_version, effective_from, effective_to, set_at, set_by, note) "
                   f"values ({q(role)}, {q(v)}, {q(first)}, {q(last)}, '2026-10-30 12:{i:02d}:00+00', {q(by)}, {q(note)});")
    attempts, seq, first_run = {}, 0, {}
    for i, (as_of, v, role, status, kind, err) in enumerate(RUNS):
        key = (as_of, v)
        attempts[key] = attempts.get(key, 0) + 1
        attempt = attempts[key]
        run_id = _uuid(as_of, v, attempt)
        started = datetime.fromisoformat(as_of).replace(tzinfo=UTC) - timedelta(hours=2) + timedelta(minutes=7 * i)
        finished = None if status == "running" else started + timedelta(minutes=3, seconds=i)
        b = body(as_of, v, role, attempt) if status in ("published", "duplicate", "conflict") else None
        cols = {"run_id": str(run_id), "product": "grades", "as_of": as_of, "model_version": v, "role": role,
                "status": "succeeded" if status == "published" else status, "attempt": attempt,
                "execution": f"qclab-grades-{i:03d}" if i % 3 else None, "qc_project_id": 38646003,
                "compile_id": f"c-{i}" if status != "closed" else None, "backtest_id": f"bt{i}" if status != "closed" else None,
                "code_hash": "c0de" + str(i), "started_at": started.isoformat(), "finished_at": finished and finished.isoformat(),
                "error_kind": kind, "error": (err or "").format(first=first_run.get(key)) or None}
        if b is not None:
            cols.update({"data_through": b["data_through"], "selected_on": as_of, "universe_name": "qc",
                         "universe_size": b["universe"]["size"], "counts": json.dumps(b["counts"]),
                         "schema_version": 2, "payload_hash": payload_hash(b)})
        if status == "published":
            seq += 1
            first_run[key] = run_id
            cols.update({"payload": to_text(b), "published_seq": seq, "published_at": finished.isoformat()})
        names = ", ".join(cols)
        out.append(f"insert into job_runs ({names}) values ({', '.join(q(x) for x in cols.values())});")
        if status == "published":
            for r in b["grades"]:
                out.append("insert into grades_rows (as_of, model_version, ticker, rank, percentile, grade, reason) values "
                           f"({q(as_of)}, {q(v)}, {q(r['ticker'])}, {q(r['rank'])}, {q(r['percentile'])}, "
                           f"{q(r['grade'])}, {q(r.get('reason'))});")
    # 别的产品的运行（旧的月度数据集任务）：/v1/runs 不能看到它
    out.append("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, qc_project_id, started_at, "
               f"finished_at) values ({q(str(_uuid('datasets')))}, 'datasets', '2026-11-03', '2026-11', 'primary', 'succeeded', "
               "1, 38652380, '2026-11-03 10:00:00+00', '2026-11-03 10:05:00+00');")
    out.append(f"select setval('job_runs_published_seq', {seq});")
    print("\n".join(out))


if __name__ == "__main__":
    main()
