"""研究：因子库和研究的登记。

    GET /api/factors                 登记的因子（名字、出处、说明、覆盖率）和每个因子最近一次上尺子的 summary
    GET /api/studies?name=&limit=    研究的登记（experiments 表里 kind = study），按名字分组，带试过几组参数
    GET /api/studies/{run_id}        一次研究的 run.json、evaluation.json 和登记

"最近一次上尺子"= 名字是 single_factor、参数 factor 等于这个因子的最近一次研究（ql study factor）。
覆盖率 = 最新的月度评级日上，股票池里这个因子不为空的比例（factors.coverage）。每日流水线算好存在 factor_coverage 里，
这里直接读；一行都没有时才现算（要读一整年的因子表）。
"""
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from quantlab.factors import coverage
from quantlab.factors.registry import FACTORS
from quantlab.research import experiments as x
from quantlab.sweetvaluelab import products as registry

from .common import run_files, save_if_allowed


def factor_list() -> list[dict]:
    """登记的因子：名字、出处、说明。"""
    import quantlab.factors.api  # noqa: F401  导入即登记
    return [{"name": f.name, "source": f.source, "note": f.note, "quarters": f.quarters, "bars": f.bars}
            for f in FACTORS.values()]


def build(connect, settings, p):
    router = APIRouter()

    @router.get("/factors")
    def factors():
        out = factor_list()
        with connect() as conn:                       # 流水线存好的（factor_coverage）；一行都没有才现算一次、存进去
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
        """product 给了：只要这个策略的研究（按登记的名字归属，registry.of_study）；每行和每组都带 product。"""
        with connect() as conn:
            rows = x.find(conn, "study", name or None, None, 1000 if product else limit)
            groups = conn.execute("select name, count(*)::int as runs, count(distinct params)::int as trials, "
                                  "max(started_at) as latest from experiments where kind = 'study' "
                                  "group by name order by max(started_at) desc").fetchall()
        for r in (*rows, *groups):
            r["product"] = registry.of_study(r["name"])
        if product:                                   # "-"：没归到任何策略的研究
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



