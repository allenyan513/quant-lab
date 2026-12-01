"""Research: the feature library and the research registry.

    GET /api/features                registered features (name, source, description, coverage) and the summary of each feature's latest ruler run
    GET /api/studies?name=&limit=    the study registry (kind = study in the experiments table), grouped by name, with how many parameter sets were tried
    GET /api/studies/{run_id}        run.json, evaluation.json and the registration of one study

"Latest ruler run" = the latest study of one feature by `ql study feature` (name single_feature, parameter feature). Runs from before
2026-12-01, when the code said factor, are registered as single_factor with parameter factor and count the same (records never change).
Coverage = the share of the stock universe where this feature is not null on the latest monthly grading day (features.coverage). The daily
pipeline computes it and stores it in feature_coverage, read directly here; it is computed on the spot only when there are no rows at all
(needs to read a whole year of the features table).
"""
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from quantlab.features import catalog, coverage
from quantlab.research import experiments as x

from .common import run_files, save_if_allowed


def feature_list() -> list[dict]:
    """Registered features: name, source, description (from features/catalog.json, so the implementations aren't imported)."""
    return catalog.load()


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/features")
    def features():
        out = feature_list()
        with connect() as conn:                       # what the pipeline stored (feature_coverage); compute once and store only if there are no rows at all
            got = coverage.latest(conn)
        if got is None:
            store = p.open_store()
            got = (None, {}) if store is None else coverage.compute(store)
            if got[0] is not None:
                save_if_allowed(connect, lambda conn: coverage.save(conn, *got))
        on, cov = got
        with connect() as conn:
            studies = conn.execute(
                "select distinct on (feature) * from (select coalesce(params->>'feature', params->>'factor') as feature, run_id, "
                "status, summary, started_at from experiments where kind = 'study' and name in ('single_feature', 'single_factor')) s "
                "order by feature, started_at desc").fetchall()
        latest = {s["feature"]: s for s in studies}
        return {"on": on, "features": [{**f, "coverage": cov.get(f["name"]), "latest": latest.get(f["name"])}
                                       for f in out]}

    @router.get("/studies")
    def studies(name: str | None = None, limit: Annotated[int, Query(ge=1, le=1000)] = 200):
        with connect() as conn:
            rows = x.find(conn, "study", name or None, None, limit)
            groups = conn.execute("select name, count(*)::int as runs, count(distinct params)::int as trials, "
                                  "max(started_at) as latest from experiments where kind = 'study' "
                                  "group by name order by max(started_at) desc").fetchall()
        return {"studies": rows, "groups": groups}

    @router.get("/studies/{run_id}")
    def study(run_id: str):
        f = run_files(p, run_id)
        with connect() as conn:
            row = x.get(conn, run_id)
            trials = x.trials(conn, row["name"]) if row else None
        if f["run"] is None and row is None:
            raise HTTPException(404, f"No such research run: {run_id}")
        return {"run_id": run_id, **f, "experiment": row, "trials": trials}

    return router



