"""假的评级内容和数据库记录：测试、后台的本地开发（quantlab/api/internal/dev.py、ql fixtures seed）用。

从 quantlab/testing/fixtures.py 分出来的评级那一半（2026-11-26）：数据目录、回测目录还在那边。
"""
import json
from datetime import date, datetime, time, timedelta
from pathlib import Path

import pandas as pd

from quantlab.data.store import Store
from quantlab.testing.fixtures import UNIVERSE, make_runs, make_store

from .contracts import grades as contract
from .contracts.payload import payload_hash, to_text


def fake_payload(store: Store, as_of: date, model_version: str = "v4", role: str | None = None,
                 factor: str = "roic", grid: str = "D") -> dict:
    """用假数据的 features 表生成一天的评级内容（schema 2）：按一个因子打分，走真的 grades.py。
    features 里没有这一天时抛 KeyError。"""
    x = store.read("features", where="date = ? and grid = ? and in_universe", params=[as_of, grid])
    if x.empty:
        raise KeyError(f"假数据的 features 表里没有 {as_of}（grid={grid}）")
    scores = pd.Series(x[factor].to_numpy(), index=x["symbol"])
    graded = contract.assign(scores, schema=2)
    reasons = {t: "missing_data" for t in scores.index[scores.isna()]}
    data_through = pd.Timestamp(x["known_date"].iloc[0]).date()
    return contract.payload(as_of, data_through, model_version, UNIVERSE, list(scores.index), graded, reasons,
                            generated_at=datetime(2025, 1, 1, 0, 0), schema=2, role=role)


def seed_database(conn, store: Store | None = None, days: int = 30) -> dict:
    """往一个迁移好的空库里造记录：版本 v4（当前版本）和 v5（补了历史、还没发布成当前版本的）、最近 days 个评级日已发布的评级、几条失败的
    运行记录，以及（表存在的话）实验登记。库里已经有模型时不做事。返回 {"days": [...], "runs": n}。

    直接写表，不调评级发布的代码。迁移 010 跑没跑过都能用。store 默认现造一个小的假数据目录。"""
    if conn.execute("select 1 from grades_models limit 1").fetchone():
        return {"days": [], "runs": 0}
    if store is None:
        import tempfile
        store = make_store(Path(tempfile.mkdtemp(prefix="quantlab-seed-")), companies=40)
    grid = store.sql("select distinct date from features where grid = 'D' order by date")["date"]
    grid = [d.date() for d in grid][-days:]
    has_product = _has_column(conn, "grades_models", "product")
    for version, text in (("v4", "假数据：按 roic 打分"), ("v5", "假数据：按 earnings_yield 打分")):
        cols = "model_version, qc_model, schema_version, universe, description" + (", product" if has_product else "")
        conn.execute(f"insert into grades_models ({cols}) values (%s, %s, 2, %s, %s{', %s' if has_product else ''})",
                     (version, version, UNIVERSE, text, *(("grades",) if has_product else ())))
    conn.execute("insert into grades_role_assignments (role, model_version, effective_from, set_by, note) "
                 "values ('primary', 'v4', %s, 'fixture', '假数据')", (grid[0],))
    runs = 0
    for d in grid:
        for version, role, factor in (("v4", "primary", "roic"), ("v5", "shadow", "earnings_yield")):   # v5 = 补的历史
            body = fake_payload(store, d, version, role=role, factor=factor)
            run_id = _insert_run(conn, "grades", d, version, role, store.version)
            conn.execute(
                "update job_runs set status = 'succeeded', finished_at = started_at + interval '40 seconds', "
                "payload = %s::json, payload_hash = %s, schema_version = 2, universe_name = %s, universe_size = %s, "
                "counts = %s::jsonb, data_through = %s, published_seq = nextval('job_runs_published_seq'), "
                "published_at = started_at + interval '40 seconds' where run_id = %s",
                (to_text(body), payload_hash(body), UNIVERSE, body["universe"]["size"], json.dumps(body["counts"]),
                 body["data_through"], run_id))
            with conn.cursor() as cur:
                cur.executemany(
                    "insert into grades_rows (as_of, model_version, ticker, rank, percentile, grade, reason) "
                    "values (%s, %s, %s, %s, %s, %s, %s)",
                    [(d, version, r["ticker"], r["rank"], r["percentile"], r["grade"], r.get("reason"))
                     for r in body["grades"]])
            runs += 1
    for d, kind, message in ((grid[-min(3, len(grid))], "data_not_ready", "假数据：FMP 还没有当天的收盘数据"),
                             (grid[-min(8, len(grid))], "internal", "假数据：RuntimeError('模拟的一次失败')")):
        run_id = _insert_run(conn, "data", d, "-", "primary", None)
        conn.execute("update job_runs set status = 'failed', error_kind = %s, error = %s, "
                     "finished_at = started_at + interval '5 seconds' where run_id = %s", (kind, message, run_id))
        runs += 1
    if conn.execute("select to_regclass('experiments') as t").fetchone()["t"]:
        for run_id in make_runs(store):
            run = json.loads((store.root / "runs" / run_id / "run.json").read_text())
            ev = store.root / "runs" / run_id / "evaluation.json"
            summary = json.loads(ev.read_text())["summary"] if ev.exists() else None
            conn.execute(
                "insert into experiments (run_id, kind, name, params, code_version, data_version, place, status, "
                "summary, error, started_at, finished_at) values (%s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)",
                (run_id, run["kind"], run["name"], json.dumps(run["params"]), run["code_version"], run["data_version"],
                 run["where"], run["status"], json.dumps(summary) if summary else None, run["error"],
                 run["started_at"], run["finished_at"]))
    return {"days": grid, "runs": runs}


def _insert_run(conn, product, as_of, model_version, role, data_version):
    import uuid
    run_id = uuid.uuid4()
    attempt = conn.execute("select count(*) + 1 as n from job_runs where product = %s and as_of = %s and model_version = %s",
                           (product, as_of, model_version)).fetchone()["n"]
    conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, code_version, "
                 "data_version, started_at) values (%s, %s, %s, %s, %s, 'running', %s, 'fixture', %s, %s)",
                 (run_id, product, as_of, model_version, role, attempt, data_version,
                  datetime.combine(as_of - timedelta(days=1), time(23, 40))))
    return run_id


def _has_column(conn, table, column) -> bool:
    return conn.execute("select 1 from information_schema.columns where table_name = %s and column_name = %s",
                        (table, column)).fetchone() is not None
