"""本地开发用的最小服务：只挂内部接口和新界面，数据全是假的（M6 文档第 5 节）。

    uv run python -m quantlab.api.internal.dev [--data ./data-dev] [--port 8000]
    cd web && pnpm dev                              # 另开一个终端：5173 端口，/api 代理到 8000

- 数据目录：--data 下没有就用 M0 的 make_store 造一份（含几个回测目录）。
- 数据库：QCLAB_DATABASE_URL 是本机的库就用它；没配就在数据目录下 pg/ 里用 initdb 起一个临时的 Postgres
  （停服务时一起停）。**不是本机的库直接拒绝**：这里会往库里造假的模型和评级。
- 迁移到最新，用 seed_database 造模型、30 天的评级、运行记录、实验登记；再造几条检查结果和证券对照的问题。
- "现在"定在假数据的最后一个评级日的中午（假数据是 2024 年的，按真实的今天，总览上什么都没有）。
- M5 的 launch 还没有（B 阶段），这里换成本地的：回测任务在后台线程里真的跑 M3 的引擎和 M2 的评估器，
  每日任务是假的（几秒后记一条"重复"的运行记录）。
"""
import argparse
import hashlib
import itertools
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import replace
from datetime import UTC, date, datetime
from datetime import time as dtime
from functools import partial
from pathlib import Path

from quantlab.core import NY, db
from quantlab.core.settings import REPO, load

from . import mount
from .providers import real_providers


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m quantlab.api.internal.dev")
    ap.add_argument("--data", type=Path, default=REPO / "data-dev")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args(argv)

    import uvicorn
    from fastapi import FastAPI
    from fastapi.responses import RedirectResponse

    from quantlab.api.cli import is_local
    from quantlab.data.store import Store
    from quantlab.testing.fixtures import make_store

    root = args.data.resolve()
    if not (root / "CURRENT").exists():
        print(f"造假数据目录：{root}（第一次要一两分钟）")
        make_store(root)
    store = Store(root)
    settings = replace(load(), data_root=root, api_token=None)
    url, stop = settings.database_url, None
    if url and not is_local(url):
        print("QCLAB_DATABASE_URL 不是本机的库。本地开发会往库里造假数据，不能连它。", file=sys.stderr)
        return 2
    if not url:
        url, stop = start_postgres(root / "pg")
    settings = replace(settings, database_url=url)
    db.migrate(url)
    connect = partial(db.connect, url)
    last_day = seed(connect, store)
    seed_studies(settings, connect, store)

    p = real_providers(settings, connect)
    noon = datetime.combine(last_day, dtime(12, 0), NY)
    jobs = LocalJobs(settings, connect, store)
    p = replace(p, now=lambda: noon, launch=jobs.launch, job_status=jobs.status)
    app = FastAPI(title="quantlab-dev", docs_url=None, redoc_url=None, openapi_url=None)
    mount(app, settings, connect, p)

    @app.get("/")
    def root_page():
        return RedirectResponse("/console", status_code=303)

    print(f"假数据：{root}；数据库：{'临时的 ' + str(root / 'pg') if stop else '本机'}；现在 = {noon:%Y-%m-%d %H:%M}（美东）")
    try:
        uvicorn.run(app, host=args.host, port=args.port)
    finally:
        if stop:
            stop()
    return 0


def start_postgres(data: Path):
    """在 data 下起一个只听 Unix 套接字的 Postgres（第一次先 initdb）。返回 (地址, 停的函数)。"""
    if not shutil.which("initdb"):
        raise SystemExit("没有 QCLAB_DATABASE_URL，也没有 initdb：装一个 Postgres，或者配一个本机的库")
    sock = Path("/tmp") / f"ql-dev-{hashlib.sha1(str(data).encode()).hexdigest()[:8]}"   # 套接字路径有长度上限
    sock.mkdir(exist_ok=True)
    env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
    if not (data / "PG_VERSION").exists():
        subprocess.run(["initdb", "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8"], check=True,
                       stdout=subprocess.DEVNULL, env=env)
    subprocess.run(["pg_ctl", "-D", str(data), "-o", f"-k {sock} -c listen_addresses=''", "-w", "-l",
                    str(data / "log"), "start"], check=True, stdout=subprocess.DEVNULL, env=env)

    def stop():
        subprocess.run(["pg_ctl", "-D", str(data), "-m", "fast", "stop"], stdout=subprocess.DEVNULL, check=False, env=env)
    return f"postgresql://postgres@/postgres?host={sock}", stop


def seed(connect, store) -> date:
    """造假的数据库记录（已经有了就不动）。返回假数据最后一个评级日。"""
    from quantlab.data import quality
    from quantlab.testing.fixtures import seed_database
    with connect() as conn:
        seed_database(conn, store)
        last = conn.execute("select max(as_of) as d from job_runs where product = 'grades'").fetchone()["d"]
        if not conn.execute("select 1 from data_checks limit 1").fetchone():
            day = conn.execute("select max(as_of) as d from job_runs where product = 'data'").fetchone()["d"] or last
            checks = quality.run_checks(store, date.fromisoformat(store.info("calendar")["max_date"]))
            quality.record_checks(conn, day, checks, store.version)
            quality.record_issues(conn, [
                {"kind": "new_security", "sid": None, "detail": {"symbol": "NEWCO", "name": "假数据：新上市的公司",
                                                                   "exchange": "NASDAQ"}},
                {"kind": "symbol_change_inferred", "sid": 40, "detail": {"old": "OLDX", "new": "NEWX",
                                                                         "why": "假数据：同一个 CIK 换了代码"}}])
    return last


def seed_studies(settings, connect, store) -> None:
    """研究页要有东西看：没有研究的登记时，让两个因子上一次尺子（和 ql study factor 做的一样）。"""
    from quantlab.research import experiments
    from quantlab.research.grading import evaluate, to_evaluation
    from quantlab.research.panel import load_panel
    with connect() as conn:
        if conn.execute("select 1 from experiments where kind = 'study' limit 1").fetchone():
            return
    for factor in ("roic", "earnings_yield"):
        params = {"factor": factor, "horizon": 12, "grid": "M", "negate": False}
        with experiments.study("single_factor", params, store=store, settings=settings, connect=connect) as run:
            d = load_panel(store, horizons=(12,), grid="M", columns=[factor])
            run.save_evaluation(to_evaluation(evaluate(d, d[factor], horizon=12), "M"))


class LocalJobs:
    """本地的 launch / status：回测在后台线程里跑真的引擎和评估器；每日任务是假的。"""

    def __init__(self, settings, connect, store):
        self.settings, self.connect, self.store = settings, connect, store
        self.jobs: dict[str, str] = {}
        self.n = itertools.count(1)

    def status(self, execution):
        return self.jobs.get(execution, "unknown")

    def launch(self, kind, args):
        name = f"local-{kind}-{datetime.now(UTC):%H%M%S}-{next(self.n)}"
        self.jobs[name] = "queued"
        target = self._backtest if kind == "backtest" else self._daily
        threading.Thread(target=self._run, args=(name, target, args), daemon=True).start()
        return name

    def _run(self, name, target, args):
        time.sleep(1)
        self.jobs[name] = "running"
        try:
            target(args)
            self.jobs[name] = "succeeded"
        except Exception as e:                                    # noqa: BLE001  本地开发：打出来就行
            print(f"{name} 失败：{e!r}", file=sys.stderr)
            self.jobs[name] = "failed"

    def _daily(self, args):
        from quantlab.core import runs
        from quantlab.products.grades import admin
        time.sleep(3)
        opt = dict(zip(args[::2], args[1::2], strict=False))
        with self.connect() as conn:
            day = date.fromisoformat(opt["--as-of"]) if "--as-of" in opt else \
                conn.execute("select max(as_of) as d from job_runs where product = 'grades'").fetchone()["d"]
            for spec in admin.on_day(conn, opt.get("--product", "grades"), day):
                run_id, _ = runs.start(conn, "grades", day, spec["model_version"], spec["role"],
                                       code_version="dev", data_version=self.store.version, execution="local")
                if runs.published(conn, "grades", day, spec["model_version"]):
                    runs.finish(conn, run_id, "duplicate")
                else:
                    runs.finish(conn, run_id, "failed", "data_not_ready", "本地开发：假的每日任务，没有真的跑")

    def _backtest(self, args):
        from quantlab.engine.api import run_algorithm
        from quantlab.research import experiments
        from quantlab.research.evaluate import evaluate_run
        opt, params = {}, {}
        for k, v in zip(args[::2], args[1::2], strict=False):
            if k == "--param":
                params.update([v.split("=", 1)])
            else:
                opt[k] = v
        run_id = opt["--run-id"]
        with self.connect() as conn:
            conn.execute("update experiments set status = 'running', data_version = %s where run_id = %s",
                         (self.store.version, run_id))
        result = run_algorithm(opt["--project"], store=self.store, start=date.fromisoformat(opt["--start"]),
                               end=date.fromisoformat(opt["--end"]), params=params, run_id=run_id)
        summary, error = None, result.error
        if result.status == "completed" and opt.get("--evaluate"):
            try:
                summary = evaluate_run(result.run_dir, self.store, horizon=int(opt["--evaluate"]))
            except Exception as e:                                 # noqa: BLE001
                error = f"评估失败：{e!r}"
        with self.connect() as conn:
            experiments.record_finish(conn, run_id, "failed" if error else "completed", summary, error)


if __name__ == "__main__":
    raise SystemExit(main())
