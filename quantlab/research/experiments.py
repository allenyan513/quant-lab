"""实验登记（契约 K14 的 experiments 表；K12 的运行目录）。

每次回测或研究都有一个运行目录 <data_root>/runs/<run_id>/（run.json、evaluation.json…）。配了数据库的话，
experiments 表里再记一行，界面的列表和"这是第几次尝试"都靠它。没配数据库时只留本地的目录，不报错。

研究里的用法：

    with experiments.study("single_factor", params={"factor": "roic", "horizon": 12}) as run:
        d = load_panel(run.store, horizons=(12,))
        ev = evaluate(d, d["roic"])
        run.save_evaluation(to_evaluation(ev))        # 写 runs/<run_id>/evaluation.json，summary 也取自它
        run.summary = {...}                           # 也可以自己填主要数字

退出时填状态和结束时间；代码块里抛异常记为失败（异常照样往外抛）。

表的读写函数（契约 K14）：record_start、record_finish、find、get、trials。
"""
import json
import math
import secrets
import traceback
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from psycopg.types.json import Jsonb

from quantlab.core.settings import Settings
from quantlab.data.store import Store

KINDS = ("backtest", "study", "live")
STATUSES = ("queued", "running", "completed", "failed")
COLUMNS = ("run_id, kind, name, params, code_version, data_version, place, status, execution, summary, error, "
           "started_at, finished_at")


def new_run_id(now: datetime | None = None) -> str:
    """<UTC 时间>-<6 位随机>，例如 20261118T233105-9f3a2c（契约 K12）。"""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    return f"{now:%Y%m%dT%H%M%S}-{secrets.token_hex(3)}"


# —— 表的读写（契约 K14）——


def record_start(conn, run: dict) -> None:
    """登记一次运行。run 是 run.json 的内容（至少有 run_id、kind、name、code_version、where、status）。
    同一个 run_id 再登记一次时更新状态和参数（回测从 queued 变成 running 时会这样）。"""
    if run["kind"] not in KINDS:
        raise ValueError(f"kind={run['kind']!r}：只能是 {KINDS}")
    status = run.get("status") or "running"
    if status not in STATUSES:
        raise ValueError(f"status={status!r}：只能是 {STATUSES}")
    conn.execute(
        "insert into experiments (run_id, kind, name, params, code_version, data_version, place, status, execution, "
        "started_at) values (%s, %s, %s, %s, %s, %s, %s, %s, %s, coalesce(%s::timestamptz, now())) "
        "on conflict (run_id) do update set status = excluded.status, params = excluded.params, "
        "data_version = coalesce(excluded.data_version, experiments.data_version), "
        "execution = coalesce(excluded.execution, experiments.execution)",
        (run["run_id"], run["kind"], run["name"], Jsonb(run.get("params") or {}), run["code_version"],
         run.get("data_version"), run.get("where") or "local", status, run.get("execution"), run.get("started_at")))


def record_finish(conn, run_id: str, status: str, summary: dict | None = None, error: str | None = None) -> None:
    """一次运行结束：completed 或 failed，带上主要数字或错误。"""
    if status not in ("completed", "failed"):
        raise ValueError(f"status={status!r}：结束时只能是 completed 或 failed")
    conn.execute("update experiments set status = %s, summary = %s, error = %s, finished_at = now() where run_id = %s",
                 (status, None if summary is None else Jsonb(summary), None if error is None else str(error)[:4000],
                  run_id))


def find(conn, kind: str | None = None, name: str | None = None, status: str | None = None, limit: int = 100,
         before: datetime | None = None) -> list[dict]:
    """登记，新的在前，可以筛选；before = 翻页用的 started_at。"""
    where, args = [], []
    for cond, value in (("kind = %s", kind), ("name = %s", name), ("status = %s", status), ("started_at < %s", before)):
        if value is not None:
            where.append(cond)
            args.append(value)
    sql = f"select {COLUMNS} from experiments"
    if where:
        sql += " where " + " and ".join(where)
    return conn.execute(sql + " order by started_at desc limit %s", (*args, limit)).fetchall()


def get(conn, run_id: str) -> dict | None:
    return conn.execute(f"select {COLUMNS} from experiments where run_id = %s", (run_id,)).fetchone()


def trials(conn, name: str) -> int:
    """这个名字一共试过多少个不同的参数组合（多重检验：试得越多，偶然过线的机会越大）。"""
    return conn.execute("select count(distinct params) as n from experiments where name = %s", (name,)).fetchone()["n"]


# —— 一次研究 ——


@dataclass
class Run:
    run_id: str
    name: str
    params: dict
    store: Store
    run_dir: Path
    summary: dict | None = None
    statistics: dict = field(default_factory=dict)
    trial: int | None = None                     # 这是同名研究的第几组参数（配了数据库才知道）

    def save_evaluation(self, evaluation: dict) -> Path:
        """写 evaluation.json（契约 K12 的格式）；summary 没填的话就用它的 summary。"""
        path = self.run_dir / "evaluation.json"
        path.write_text(json.dumps(_jsonable(evaluation), ensure_ascii=False, allow_nan=False))
        if self.summary is None:
            self.summary = evaluation.get("summary")
        return path


@contextmanager
def study(name: str, params: dict | None = None, *, store: Store | None = None, settings: Settings | None = None,
          connect: Callable | None = None, kind: str = "study"):
    """一次研究：建运行目录、写 run.json、登记；退出时填状态。见模块说明。
    connect：() -> 数据库连接的上下文管理器；默认按 settings.database_url，没配就不登记。"""
    if settings is None:
        from quantlab.core.settings import load
        settings = load()
    store = store or Store(settings.data_root)
    if connect is None and settings.database_url:
        from quantlab.core import db
        url = settings.database_url

        def connect():
            return db.connect(url)
    run_id = new_run_id()
    run_dir = store.root / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    meta = {"run_id": run_id, "kind": kind, "name": name, "params": params or {}, "start": None, "end": None,
            "code_version": settings.code_version, "data_version": store.version,
            "where": "cloud" if settings.execution else "local", "execution": settings.execution,
            "status": "running", "started_at": _now(), "finished_at": None, "statistics": {}, "error": None}
    _write(run_dir, meta)
    run = Run(run_id, name, meta["params"], store, run_dir)
    if connect is not None:
        with connect() as conn:
            record_start(conn, meta)
            run.trial = trials(conn, name)
    try:
        yield run
    except BaseException as e:
        meta.update(status="failed", error=repr(e), finished_at=_now(), statistics=run.statistics,
                    summary=_jsonable(run.summary))
        _write(run_dir, meta)
        (run_dir / "log.txt").write_text("".join(traceback.format_exception(e)))
        if connect is not None:
            with connect() as conn:
                record_finish(conn, run_id, "failed", _jsonable(run.summary), repr(e))
        raise
    meta.update(status="completed", finished_at=_now(), statistics=run.statistics, summary=_jsonable(run.summary))
    _write(run_dir, meta)
    if connect is not None:
        with connect() as conn:
            record_finish(conn, run_id, "completed", _jsonable(run.summary))


def local_runs(root: Path, name: str | None = None, kind: str | None = None) -> list[dict]:
    """本地运行目录里的 run.json，新的在前。没配数据库时 ql study list 用它。"""
    out = []
    for path in sorted((Path(root) / "runs").glob("*/run.json"), reverse=True):
        try:
            meta = json.loads(path.read_text())
        except (OSError, ValueError):
            continue
        if (name is None or meta.get("name") == name) and (kind is None or meta.get("kind") == kind):
            out.append(meta)
    return out


def push(conn, root: Path, kinds: tuple[str, ...] = ("study",)) -> dict:
    """把本机运行目录里的记录登记进数据库（ql study push）。本机做研究时一般不连线上库，登记只留在 run.json 里；
    后台的研究页读的是库，所以要推一次。按 run_id 合并，可以反复推：库里已有的更新，没有的新增。
    主要数字取 run.json 的 summary；老的记录里没有，就取 evaluation.json 的 summary。还在跑的不推。
    返回 {"pushed": 推了几条, "skipped": 跳过几条, "no_summary": 其中几条没有主要数字}。"""
    out = {"pushed": 0, "skipped": 0, "no_summary": 0}
    for meta in reversed(local_runs(root)):                       # 旧的先推
        if meta.get("kind") not in kinds or meta.get("status") not in ("completed", "failed") or not meta.get("run_id"):
            out["skipped"] += 1
            continue
        summary = meta.get("summary")
        if summary is None:
            try:
                summary = json.loads((Path(root) / "runs" / meta["run_id"] / "evaluation.json").read_text())["summary"]
            except (OSError, ValueError, KeyError):
                summary = None
        record_start(conn, {**meta, "code_version": meta.get("code_version") or "unknown"})
        conn.execute("update experiments set status = %s, summary = %s, error = %s, "
                     "finished_at = coalesce(%s::timestamptz, finished_at, now()) where run_id = %s",
                     (meta["status"], None if summary is None else Jsonb(_jsonable(summary)),
                      None if meta.get("error") is None else str(meta["error"])[:4000], meta.get("finished_at"),
                      meta["run_id"]))
        out["pushed"] += 1
        out["no_summary"] += summary is None
    return out


def _write(run_dir: Path, meta: dict) -> None:
    (run_dir / "run.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1, default=str))


def _now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _jsonable(v):
    """能放进 JSON 的样子：numpy 的数变成 Python 的数，空值和无穷变成 None。"""
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    if isinstance(v, list | tuple):
        return [_jsonable(x) for x in v]
    if hasattr(v, "item") and not isinstance(v, str | bytes):
        v = v.item()
    if isinstance(v, float) and not math.isfinite(v):
        return None
    if v is None or isinstance(v, bool | int | float | str):
        return v
    return str(v)
