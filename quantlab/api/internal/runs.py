"""任务：运行记录（M0 的 core.runs）和启动每日任务（M5 的 launch，经过提供者）。

    GET  /api/runs?product=&status=&model=&from=&to=&limit=&before=
    GET  /api/runs/{run_id}
    POST /api/runs/daily       {as_of?, product?, models?, test?, force?} → {execution}。重跑和补跑都是它
    GET  /api/jobs/{execution}
"""
from datetime import date, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel

from quantlab.core import runs
from quantlab.products import registry

PRODUCTS = (*registry.keys(), "data", "features")


class Daily(BaseModel):
    as_of: date | None = None
    product: str | None = None
    models: list[str] = []
    test: bool = False
    force: bool = False


def view(r, full=False):
    out = {k: v for k, v in r.items() if k not in ("payload", "payload_text")}
    out["run_id"] = str(r["run_id"])
    if not full and out.get("error"):
        out["error"] = out["error"][:300]
    return out


def daily_args(body: Daily) -> list[str]:
    """K13 的每日任务命令行：daily [--as-of D] [--product P] [--models a,b] [--test] [--force]。"""
    args = []
    if body.as_of:
        args += ["--as-of", body.as_of.isoformat()]
    if body.product:
        if body.product not in registry.keys():
            raise HTTPException(400, f"product 只能是 {list(registry.keys())} 之一")
        args += ["--product", body.product]
    models = [m.strip() for m in body.models if m.strip()]
    if models:
        args += ["--models", ",".join(models)]
    if body.test:
        args.append("--test")
    if body.force:
        args.append("--force")
    return args


ACTIONS_URL = "https://github.com/allenyan513/quant-lab/actions/workflows/daily.yml"


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/runs")
    def run_list(product: str = "grades", status: str | None = None, model: str | None = None,
                 first: Annotated[date | None, Query(alias="from")] = None,
                 last: Annotated[date | None, Query(alias="to")] = None,
                 limit: Annotated[int, Query(ge=1, le=1000)] = 100, before: datetime | None = None):
        if product not in (*PRODUCTS, "all"):
            raise HTTPException(400, f"product 只能是 {', '.join(PRODUCTS)} 或 all")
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
            raise HTTPException(400, "run_id 不是 UUID") from None
        with connect() as conn:
            row = conn.execute(f"select {runs.COLUMNS} from job_runs where run_id = %s", (key,)).fetchone()
        if row is None:
            raise HTTPException(404, "没有这条运行记录")
        return view(row, full=True)

    @router.get("/capabilities")
    def capabilities():
        """后台哪些操作能做。不能发起任务时，前端把按钮置灰，告诉去哪做。"""
        return {"launch": p.can_launch(), "actions_url": ACTIONS_URL}

    @router.post("/runs/daily")
    def daily(body: Daily):
        if not p.can_launch():
            raise HTTPException(503, f"后台还不能发起任务：重跑、补跑在 GitHub Actions 里手动跑（{ACTIONS_URL}）")
        args = daily_args(body)
        execution = p.launch("daily", args)
        return {"execution": execution, "args": args}

    @router.get("/jobs/{execution:path}")
    def job(execution: str):
        return {"execution": execution, "status": p.job_status(execution)}

    return router
