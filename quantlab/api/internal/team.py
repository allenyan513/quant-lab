"""登记的策略（quantlab/engine/registry.py，2026-11-26）：后台左边列出所有人的策略，点进去看每一次回测。

    GET  /api/team/strategies            全部登记的策略：名字、显示名、作者、说明、回测次数、最近一次
    GET  /api/team/strategies/{name}     一个策略：登记信息、每一次回测（experiments，kind = backtest，name = 策略名），
                                         新的在前，带统计（summary.statistics：年化、夏普、最大回撤……），
                                         has_curve（传了净值曲线）、engine_standard（引擎和这台服务器的代码一样：
                                         线上跑的是 main，所以线上看就是"和 main 一样"；没记指纹的旧回测是 null）
    GET  /api/team/strategies/{name}/curves?ids=a,b   这几次回测的净值曲线（backtest_curves），叠在一起比

登记用命令行 ql new，后台不能改。
"""
from fastapi import APIRouter, HTTPException

from quantlab.engine import registry
from quantlab.research.experiments import COLUMNS

from .common import plain

LIMIT = 200


def build(connect, settings, p):
    router = APIRouter(prefix="/team")

    @router.get("/strategies")
    def strategies():
        with connect() as conn:
            rows = registry.all_strategies(conn)
        return {"strategies": plain(rows)}

    @router.get("/strategies/{name}")
    def strategy(name: str):
        with connect() as conn:
            row = registry.get(conn, name)
            if row is None:
                raise HTTPException(404, f"{name} is not registered (register it with ql new)")
            cols = ", ".join(f"e.{c.strip()}" for c in COLUMNS.split(","))
            runs = conn.execute(f"select {cols}, (c.run_id is not null) as has_curve from experiments e "
                                "left join backtest_curves c on c.run_id = e.run_id "
                                "where e.kind = 'backtest' and e.name = %s order by e.started_at desc limit %s",
                                (name, LIMIT)).fetchall()
        mine = registry.engine_fingerprint()
        for r in runs:
            fp = (r["summary"] or {}).get("engine")
            r["engine_standard"] = None if fp is None else fp == mine
        return {"strategy": plain(row), "backtests": plain(runs)}

    @router.get("/strategies/{name}/curves")
    def curves(name: str, ids: str):
        want = [i for i in ids.split(",") if i][:10]
        with connect() as conn:
            got = {c["run_id"]: c for c in registry.curves(conn, want)}
            names = {r["run_id"] for r in conn.execute(
                "select run_id from experiments where run_id = any(%s) and name = %s", (want, name)).fetchall()}
        return {"curves": [got[i] for i in want if i in got and i in names]}

    return router
