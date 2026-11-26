"""登记的策略（quantlab/engine/registry.py，2026-11-26）：后台左边列出所有人的策略，点进去看每一次回测。

    GET  /api/team/strategies            全部登记的策略：名字、显示名、作者、说明、回测次数、最近一次
    GET  /api/team/strategies/{name}     一个策略：登记信息、每一次回测（experiments，kind = backtest，name = 策略名），
                                         新的在前，带统计（summary.statistics：年化、夏普、最大回撤……）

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
                raise HTTPException(404, f"没有登记过 {name}（ql new 登记）")
            runs = conn.execute(f"select {COLUMNS} from experiments where kind = 'backtest' and name = %s "
                                "order by started_at desc limit %s", (name, LIMIT)).fetchall()
        return {"strategy": plain(row), "backtests": plain(runs)}

    return router
