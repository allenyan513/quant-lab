"""Run records (core.runs). Reruns and backfills are not started from the console: run them manually in GitHub Actions (.github/workflows/daily.yml).

    GET  /api/runs?product=&status=&model=&from=&to=&limit=&before=
    GET  /api/runs/{run_id}
"""
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query

from quantlab.core import runs
from quantlab.sweetvaluelab import products as registry

PRODUCTS = (*registry.keys(), "data", "features")


def view(r, full=False):
    out = {k: v for k, v in r.items() if k not in ("payload", "payload_text")}
    out["run_id"] = str(r["run_id"])
    if not full and out.get("error"):
        out["error"] = out["error"][:300]
    return out


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/runs")
    def run_list(product: str = "grades", status: str | None = None, model: str | None = None,
                 first: Annotated[date | None, Query(alias="from")] = None,
                 last: Annotated[date | None, Query(alias="to")] = None,
                 limit: Annotated[int, Query(ge=1, le=1000)] = 100, before: datetime | None = None):
        if product not in (*PRODUCTS, "all"):
            raise HTTPException(400, f"product must be one of {', '.join(PRODUCTS)} or all")
        with connect() as conn:
            rows = runs.search(conn, None if product == "all" else product, first, last, model or None, status or None,
                               limit, before)
            models = [r["model_version"] for r in conn.execute(
                "select distinct model_version from job_runs where product = %s order by 1", (product,)).fetchall()]
        return {"runs": [view(r) for r in rows], "models": models,
                "next_before": rows[-1]["started_at"] if len(rows) == limit else None}

    @router.get("/runs/{run_id}")
    def one(run_id: str):
        try:
            key = UUID(run_id)
        except ValueError:
            raise HTTPException(400, "run_id is not a UUID") from None
        with connect() as conn:
            row = conn.execute(f"select {runs.COLUMNS} from job_runs where run_id = %s", (key,)).fetchone()
        if row is None:
            raise HTTPException(404, "No such run")
        return view(row, full=True)

    return router
