"""回测和策略。列表来自 experiments 表（M2，kind = backtest），详情读运行目录 runs/<run_id>/。

    GET  /api/backtests?name=&status=&limit=&before=
    POST /api/backtests                       {project, start, end, params, evaluate} → {run_id, execution}
    GET  /api/backtests/compare?ids=a,b,c
    GET  /api/backtests/{run_id}              run.json 加 evaluation.json 的 summary、有评级内容的日子
    GET  /api/backtests/{run_id}/evaluation   整个 evaluation.json
    GET  /api/backtests/{run_id}/log?tail=500
    GET  /api/backtests/{run_id}/charts
    GET  /api/backtests/{run_id}/grades/{date}
    GET  /api/strategies
    GET  /api/strategies/{name}/files/{path}  只读；只允许 strategies/<name>/ 下的 .py 和 .json
"""
import re
from collections import deque
from datetime import date, datetime
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel

from quantlab.products import registry

from .common import RUN_ID, read_json, run_dir, run_files


def _find_in(conn, names, status, limit, before):
    """回测登记里名字在 names 里的，新的在前（experiments.find 只能按一个名字筛）。"""
    if not names:
        return []
    from quantlab.research.experiments import COLUMNS
    where, args = ["kind = 'backtest'", "name = any(%s)"], [list(names)]
    for cond, value in (("status = %s", status), ("started_at < %s", before)):
        if value is not None:
            where.append(cond)
            args.append(value)
    return conn.execute(f"select {COLUMNS} from experiments where {' and '.join(where)} order by started_at desc limit %s",
                        (*args, limit)).fetchall()

NAME = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.-]*$")
READABLE = (".py", ".json")


class NewBacktest(BaseModel):
    project: str
    start: date
    end: date
    params: dict[str, str] = {}
    evaluate: int | None = 12


def backtest_args(run_id: str, body: NewBacktest) -> list[str]:
    """K13 的回测任务命令行。"""
    args = ["--run-id", run_id, "--project", body.project, "--start", body.start.isoformat(),
            "--end", body.end.isoformat()]
    for k, v in body.params.items():
        if not NAME.match(k) or "=" in k:
            raise HTTPException(400, f"参数名 {k!r} 不对")
        args += ["--param", f"{k}={v}"]
    if body.evaluate:
        args += ["--evaluate", str(body.evaluate)]
    return args


def build(connect, settings, p):
    router = APIRouter()
    x = p.experiments

    @router.get("/backtests")
    def backtests(name: str | None = None, status: str | None = None,
                  limit: Annotated[int, Query(ge=1, le=500)] = 100, before: datetime | None = None,
                  product: str | None = None):
        """product 给了：只要这个策略的算法（登记表里的 algorithms）跑的回测。"""
        mine = list(registry.get(product).algorithms) if product else None
        if mine is not None and name and name not in mine:
            mine = []
        with connect() as conn:
            if mine is None:
                rows = x.find(conn, "backtest", name or None, status or None, limit, before)
            else:
                rows = _find_in(conn, [name] if name else mine, status or None, limit, before)
            names = [r["name"] for r in conn.execute(
                "select distinct name from experiments where kind = 'backtest' order by 1").fetchall()]
        if mine is not None:
            names = [n for n in names if n in registry.get(product).algorithms]
        for r in rows:                                      # 起止日期只在 run.json 里
            run = read_json(run_dir(p, r["run_id"]) / "run.json") if RUN_ID.match(r["run_id"]) else None
            r["start"], r["end"] = (run or {}).get("start"), (run or {}).get("end")
        return {"backtests": rows, "names": names,
                "next_before": rows[-1]["started_at"] if len(rows) == limit else None}

    @router.post("/backtests")
    def new(body: NewBacktest):
        if not NAME.match(body.project) or not (p.strategies_root / body.project / "main.py").is_file():
            raise HTTPException(400, f"没有这个策略：{body.project}")
        if body.end < body.start:
            raise HTTPException(400, "结束日期在开始日期之前")
        if not p.can_launch():                    # 先问能不能发起，免得登记一行注定失败的回测
            raise HTTPException(503, "后台还不能发起回测：在本机用 ql backtest <算法> --start … --end …，跑完会登记进库、后台看得到")
        run_id = x.new_run_id()
        args = backtest_args(run_id, body)
        run = {"run_id": run_id, "kind": "backtest", "name": body.project, "params": body.params,
               "code_version": settings.code_version, "data_version": None,
               "where": "cloud" if settings.gcp_project else "local", "status": "queued"}
        with connect() as conn:
            x.record_start(conn, run)
        try:
            execution = p.launch("backtest", args)
        except Exception as e:
            with connect() as conn:
                x.record_finish(conn, run_id, "failed", error=f"启动失败：{e}")
            raise
        with connect() as conn:
            conn.execute("update experiments set execution = %s where run_id = %s", (execution, run_id))
        return {"run_id": run_id, "execution": execution, "args": args}

    @router.get("/backtests/compare")
    def compare(ids: str):
        out = []
        for run_id in [i.strip() for i in ids.split(",") if i.strip()][:8]:
            f = run_files(p, run_id)
            ev = f["evaluation"] or {}
            out.append({"run_id": run_id, "run": f["run"], "summary": ev.get("summary"),
                        "monthly": [{"date": m["date"], "main": m.get("main")} for m in ev.get("monthly", [])]})
        return {"backtests": out}

    @router.get("/backtests/{run_id}")
    def one(run_id: str):
        f = run_files(p, run_id)
        with connect() as conn:
            row = x.get(conn, run_id)
            trials = x.trials(conn, row["name"]) if row else None
        if f["run"] is None and row is None:
            raise HTTPException(404, f"没有这次回测：{run_id}")
        ev = f["evaluation"]
        d = run_dir(p, run_id)
        return {"run_id": run_id, "run": f["run"], "experiment": row, "trials": trials,
                "summary": ev.get("summary") if ev else (row or {}).get("summary"),
                "has_evaluation": ev is not None, "has_log": (d / "log.txt").is_file(),
                "grade_days": sorted(g.stem for g in (d / "grades").glob("*.json")) if (d / "grades").is_dir() else []}

    @router.get("/backtests/{run_id}/evaluation")
    def evaluation(run_id: str):
        ev = read_json(run_dir(p, run_id) / "evaluation.json")
        if ev is None:
            raise HTTPException(404, "这次运行没有评估结果")
        return ev

    @router.get("/backtests/{run_id}/log")
    def log(run_id: str, tail: Annotated[int, Query(ge=1, le=200000)] = 500):
        path = run_dir(p, run_id) / "log.txt"
        if not path.is_file():
            raise HTTPException(404, "没有日志")
        with path.open(encoding="utf-8", errors="replace") as f:
            total, lines = 0, deque(maxlen=tail)
            for line in f:
                total += 1
                lines.append(line.rstrip("\n"))
        return {"total": total, "lines": list(lines)}

    @router.get("/backtests/{run_id}/charts")
    def charts(run_id: str):
        d = run_dir(p, run_id) / "charts"
        out = {}
        for path in sorted(d.glob("*.json")) if d.is_dir() else []:
            out[path.stem] = (read_json(path) or {}).get("series", {})
        return {"charts": out}

    @router.get("/backtests/{run_id}/grades/{day}")
    def grades(run_id: str, day: date):
        body = read_json(run_dir(p, run_id) / "grades" / f"{day.isoformat()}.json")
        if body is None:
            raise HTTPException(404, f"这次回测在 {day} 没有评级")
        return body

    @router.get("/strategies")
    def strategies():
        root = p.strategies_root
        with connect() as conn:
            latest = {r["name"]: r for r in conn.execute(
                "select distinct on (name) run_id, name, status, summary, started_at, finished_at from experiments "
                "where kind = 'backtest' order by name, started_at desc").fetchall()}
            live = {r["name"] for r in conn.execute("select distinct name from experiments where kind = 'live'").fetchall()}
            counts = {r["name"]: r["n"] for r in conn.execute(
                "select name, count(*)::int as n from experiments where kind = 'backtest' group by name").fetchall()}
        out = []
        for d in sorted(root.iterdir()) if root.is_dir() else []:
            if not (d / "main.py").is_file():
                continue
            config = read_json(d / "config.json") or {}
            out.append({"name": d.name, "files": _files(d), "description": config.get("description", ""),
                        "params": config.get("parameters", {}), "doc": _docstring(d / "main.py"),
                        "latest": latest.get(d.name), "backtests": counts.get(d.name, 0), "live": d.name in live})
        return {"strategies": out}

    @router.get("/strategies/{name}/files/{path:path}", response_class=PlainTextResponse)
    def strategy_file(name: str, path: str):
        if not NAME.match(name) or ".." in path.split("/") or ".." in path or path.startswith("/"):
            raise HTTPException(400, "路径不对")
        base = (p.strategies_root / name).resolve()
        f = (base / path).resolve()
        if not f.is_relative_to(base) or f.suffix not in READABLE:
            raise HTTPException(400, "只能读策略文件夹里的 .py 和 .json")
        if not f.is_file():
            raise HTTPException(404, "没有这个文件")
        return PlainTextResponse(f.read_text(encoding="utf-8", errors="replace"))

    return router


def _files(d):
    return sorted(str(f.relative_to(d)) for f in d.rglob("*")
                  if f.is_file() and f.suffix in READABLE and "__pycache__" not in f.parts)


def _docstring(path):
    """main.py 里第一个类的说明的第一段（列表里显示一句）。"""
    text = path.read_text(encoding="utf-8", errors="replace")
    m = re.search(r'class \w+\(.*?\):\s*\n\s*"""(.*?)(?:\n\s*\n|""")', text, re.S)
    return " ".join(m.group(1).split()) if m else ""

