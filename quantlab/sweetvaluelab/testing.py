"""Fake grade content and database records: for tests and local console development (quantlab/api/internal/dev.py,
ql fixtures seed).

The grades half split out of quantlab/testing/fixtures.py (2026-11-26): the data and backtest directories stay there.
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
    """Generate one day of grade content (schema 2) from the fake features table: score by one feature, through the
    real grades.py. Raises KeyError if the day is not in features."""
    x = store.read("features", where="date = ? and grid = ? and in_universe", params=[as_of, grid])
    if x.empty:
        raise KeyError(f"{as_of} is not in the fake features table (grid={grid})")
    scores = pd.Series(x[factor].to_numpy(), index=x["symbol"])
    graded = contract.assign(scores, schema=2)
    reasons = {t: "missing_data" for t in scores.index[scores.isna()]}
    data_through = pd.Timestamp(x["known_date"].iloc[0]).date()
    return contract.payload(as_of, data_through, model_version, UNIVERSE, list(scores.index), graded, reasons,
                            generated_at=datetime(2025, 1, 1, 0, 0), schema=2, role=role)


def seed_database(conn, store: Store | None = None, days: int = 30) -> dict:
    """Fill an empty migrated database: versions v4 (current) and v5 (history backfilled, not yet released as current),
    published grades for the last `days` grading days, a few failed runs, and (if the table exists) experiment records.
    Does nothing if the database already has models. Returns {"days": [...], "runs": n}.

    Writes the tables directly, without the grade publishing code. Works whether or not migration 010 has run. store
    defaults to a small fake data directory built on the spot."""
    if conn.execute("select 1 from grades_models limit 1").fetchone():
        return {"days": [], "runs": 0}
    if store is None:
        import tempfile
        store = make_store(Path(tempfile.mkdtemp(prefix="quantlab-seed-")), companies=40)
    grid = store.sql("select distinct date from features where grid = 'D' order by date")["date"]
    grid = [d.date() for d in grid][-days:]
    has_product = _has_column(conn, "grades_models", "product")
    for version, text in (("v4", "fake data: scored by roic"), ("v5", "fake data: scored by earnings_yield")):
        cols = "model_version, qc_model, schema_version, universe, description" + (", product" if has_product else "")
        conn.execute(f"insert into grades_models ({cols}) values (%s, %s, 2, %s, %s{', %s' if has_product else ''})",
                     (version, version, UNIVERSE, text, *(("grades",) if has_product else ())))
    conn.execute("insert into grades_role_assignments (role, model_version, effective_from, set_by, note) "
                 "values ('primary', 'v4', %s, 'fixture', 'fake data')", (grid[0],))
    runs = 0
    for d in grid:
        for version, role, factor in (("v4", "primary", "roic"), ("v5", "shadow", "earnings_yield")):   # v5 = backfilled history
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
    for d, kind, message in ((grid[-min(3, len(grid))], "data_not_ready", "fake data: FMP has no close for the day yet"),
                             (grid[-min(8, len(grid))], "internal", "fake data: RuntimeError('a simulated failure')")):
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
