"""run_algorithm：跑一个 QC 写法的策略，写出运行目录。

策略是一个文件夹，入口 main.py，和 QC 的项目布局一样。加载时把文件夹放到 sys.path 最前面，所以同一个文件夹里的
`import grades` 能用（QC 的规则）；运行结束把这些模块从 sys.modules 清掉，两个策略的同名模块不互相污染。
"""
from __future__ import annotations

import importlib
import inspect
import json
import sys
from datetime import date
from pathlib import Path

from quantlab.contracts.errors import NotSupported
from quantlab.core import settings as settings_mod
from quantlab.data.store import Store

from .algorithm import QCAlgorithm
from .loop import Engine
from .objectstore import ObjectStore
from .results import Results, RunResult, new_run_id

STRATEGIES = settings_mod.REPO / "strategies"

__all__ = ["RunResult", "run_algorithm", "resolve_project"]


def resolve_project(project: str | Path) -> Path:
    """策略文件夹（里面有 main.py），或 strategies/ 下的名字。"""
    p = Path(project)
    for cand in (p, STRATEGIES / str(project)):
        if (cand / "main.py").is_file():
            return cand.resolve()
    raise FileNotFoundError(f"cannot find strategy {project}: it is neither a folder with a main.py nor a name under {STRATEGIES}")


def _config_params(project_dir: Path) -> dict[str, str]:
    f = project_dir / "config.json"
    if not f.is_file():
        return {}
    params = json.loads(f.read_text(encoding="utf-8")).get("parameters") or {}
    return {str(k): str(v) for k, v in params.items()}


def _module_names(project_dir: Path) -> set[str]:
    names = {p.stem for p in project_dir.glob("*.py")}
    names |= {p.name for p in project_dir.iterdir() if p.is_dir() and (p / "__init__.py").is_file()}
    return names


class _Loaded:
    """把策略文件夹挂到 sys.path 上、导入 main、找到 QCAlgorithm 的子类；退出时恢复原样。"""

    def __init__(self, project_dir: Path):
        self.dir = project_dir
        self.names = _module_names(project_dir)
        self.saved: dict = {}

    def __enter__(self) -> type[QCAlgorithm]:
        for n in list(sys.modules):
            if n.split(".")[0] in self.names:
                self.saved[n] = sys.modules.pop(n)        # 别的地方导入过的同名模块：先挪开，结束时放回去
        sys.path.insert(0, str(self.dir))
        importlib.invalidate_caches()
        main = importlib.import_module("main")
        found = [c for _, c in inspect.getmembers(main, inspect.isclass)
                 if issubclass(c, QCAlgorithm) and c is not QCAlgorithm and c.__module__ == main.__name__]
        if not found:
            raise TypeError(f"{self.dir / 'main.py'} has no subclass of QCAlgorithm")
        if len(found) > 1:
            raise TypeError(f"{self.dir / 'main.py'} has {len(found)} subclasses of QCAlgorithm: "
                            f"{[c.__name__ for c in found]}; there must be exactly one")
        return found[0]

    def __exit__(self, *exc) -> None:
        for n in list(sys.modules):
            if n.split(".")[0] in self.names:
                del sys.modules[n]
        sys.modules.update(self.saved)
        try:
            sys.path.remove(str(self.dir))
        except ValueError:
            pass


def run_algorithm(project: str | Path, *, store: Store, start: date, end: date,
                  params: dict[str, str] | None = None, live_mode: bool = False,
                  run_dir: Path | None = None, objects_dir: Path | None = None,
                  run_id: str | None = None) -> RunResult:
    """跑一个 QC 写法的策略。project：策略文件夹（里面有 main.py）或它的名字（在 strategies/ 下找）。
    start、end：算法时钟走过的第一个和最后一个交易日。每日生产是 start == end == 评级日，live_mode=True。
    （扩展：start / end 可以是 None，这时用算法里 set_start_date / set_end_date 设的。）
    run_dir 默认 <data_root>/runs/<run_id>/；objects_dir 默认 <data_root>/objects/<项目名>/。
    算法抛异常：status="failed"，error 里是异常信息，已经写出的产物保留。
    调了没实现的接口（NotSupported）：run.json 记成 failed，然后照样抛出——这是写策略的人要改的，不吞。"""
    project_dir = resolve_project(project)
    run_id = run_id or new_run_id()
    run_dir = Path(run_dir or store.root / "runs" / run_id)
    objects_dir = Path(objects_dir or store.root / "objects" / project_dir.name)
    params = {**_config_params(project_dir), **{str(k): str(v) for k, v in (params or {}).items()}}
    settings = settings_mod.load()
    results = Results(run_dir, run_id, kind="live" if live_mode else "backtest", name=project_dir.name,
                      params=params, start=start, end=end, data_version=store.version,
                      code_version=settings.code_version, where="cloud" if settings.execution else "local")
    if live_mode:
        objects = ObjectStore(objects_dir, [objects_dir])
    else:
        objects = ObjectStore(run_dir / "objects", [objects_dir])
    engine = None
    try:
        with _Loaded(project_dir) as cls:
            engine = Engine(cls(), store, start, end, live_mode, results, objects, params)
            engine.run()
        return _finish(results, engine, objects, live_mode, "completed")
    except NotSupported as e:
        _finish(results, engine, objects, live_mode, "failed", error=f"{e}")
        raise
    except Exception as e:
        return _finish(results, engine, objects, live_mode, "failed", error=repr(e))


def _finish(results: Results, engine: Engine | None, objects: ObjectStore, live_mode: bool, status: str,
            error: str | None = None) -> RunResult:
    extra = {}
    if engine is not None:
        try:
            extra.update(engine.trading_report())
        except Exception as e:  # noqa: BLE001 —— 统计算不出来不该让一次跑完的回测变成失败
            engine.log("ERROR", f"Engine: could not compute the trading statistics: {e!r}")
    if results.insight_days:
        extra["Insight Days"] = str(len(results.insight_days))
    if error is not None and engine is not None:
        engine.log("ERROR", f"Engine: run failed: {error}")
    return results.finish(status, error=error, extra=extra)
