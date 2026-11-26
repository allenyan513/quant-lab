"""Research: the factor library and the research registry.

    GET /api/factors                 registered factors (name, source, description, coverage) and the summary of each factor's latest ruler run
    GET /api/studies?name=&limit=    the study registry (kind = study in the experiments table), grouped by name, with how many parameter sets were tried
    GET /api/studies/{run_id}        run.json, evaluation.json and the registration of one study

"Latest ruler run" = the latest study whose name is single_factor and whose parameter factor equals this factor (ql study factor).
Coverage = the share of the stock universe where this factor is not null on the latest monthly rating day (factors.coverage). The daily pipeline computes it and stores it in factor_coverage,
read directly here; it is computed on the spot only when there are no rows at all (needs to read a whole year of the feature table).
"""
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from quantlab.factors import coverage
from quantlab.factors.registry import FACTORS
from quantlab.research import experiments as x
from quantlab.sweetvaluelab import products as registry

from .common import run_files, save_if_allowed


def factor_list() -> list[dict]:
    """Registered factors: name, source, description."""
    import quantlab.factors.api  # noqa: F401  importing registers them
    return [{"name": f.name, "source": f.source, "note": f.note, "quarters": f.quarters, "bars": f.bars}
            for f in FACTORS.values()]


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/factors")
    def factors():
        out = factor_list()
        with connect() as conn:                       # what the pipeline stored (factor_coverage); compute once and store only if there are no rows at all
            got = coverage.latest(conn)
        if got is None:
            store = p.open_store()
            got = (None, {}) if store is None else coverage.compute(store)
            if got[0] is not None:
                save_if_allowed(connect, lambda conn: coverage.save(conn, *got))
        on, cov = got
        with connect() as conn:
            studies = conn.execute(
                "select distinct on (params->>'factor') params->>'factor' as factor, run_id, status, summary, "
                "started_at from experiments where kind = 'study' and name = 'single_factor' "
                "order by params->>'factor', started_at desc").fetchall()
        latest = {s["factor"]: s for s in studies}
        return {"on": on, "factors": [{**f, "coverage": cov.get(f["name"]), "latest": latest.get(f["name"])}
                                      for f in out]}

    @router.get("/studies")
    def studies(name: str | None = None, limit: Annotated[int, Query(ge=1, le=1000)] = 200,
                product: str | None = None):
        """product given: only the studies of this strategy (by the registered name, registry.of_study); each row and group carries product."""
        with connect() as conn:
            rows = x.find(conn, "study", name or None, None, 1000 if product else limit)
            groups = conn.execute("select name, count(*)::int as runs, count(distinct params)::int as trials, "
                                  "max(started_at) as latest from experiments where kind = 'study' "
                                  "group by name order by max(started_at) desc").fetchall()
        for r in (*rows, *groups):
            r["product"] = registry.of_study(r["name"])
        if product:                                   # "-": studies not assigned to any strategy
            want = None if product == "-" else product
            rows = [r for r in rows if r["product"] == want][:limit]
            groups = [g for g in groups if g["product"] == want]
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



