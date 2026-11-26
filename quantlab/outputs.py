"""策略每天的结果：平台给外面（比如 sweetvaluelab.com）的唯一出口（2026-11-26）。

平台只管"每个策略每天看好谁、多看好"，不做分档、发布这类业务：谁要用，谁按策略 ID 读结果自己做。

    live_strategies()                         strategies/*/config.json 里 "live": true 的策略：每日流水线每天跑它们
    produce(settings, store, strategy, day)   跑这一天（引擎的 live 模式），把看法包成结果文件，写进数据目录、传到桶里；
                                              已经有了就不再写（写了不改）
    read(root, strategy_id, day)              读一天的结果

桶里的样子：
    results/<策略ID>/<日期>.json      一天一份，写了不改
    results/<策略ID>/index.json       {"strategy", "latest", "version", "days": [...]}：每天更新，读的人看它就知道有没有新的
外面怎么读：GET <服务>/files/results/<策略ID>/<日期>.json，带只读令牌（quantlab/api/files.py）。

结果文件（format 1）：
    {"format": 1, "strategy": "long_12m", "version": "v5", "as_of": "2026-11-27", "data_through": "2026-11-26",
     "horizon": "12 个月", "generated_at": "...Z", "code_version": "...", "data_version": "...", "params": {...},
     "insights": [{"symbol", "sid", "direction": "up|down|flat", "period_days", "magnitude", "confidence",
                   "weight", "tag", "source_model"}, ...]}
insights 就是引擎记下的那一天的看法（quantlab/engine/results.py 的 insight_row），平台不再加工。
排名类的策略（long_12m、short_7d）：打上分的是 up，magnitude 是分数（越大越看好）；没打上分的是 flat，tag 是原因。
"""
from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from quantlab.contracts.errors import QuantLabError
from quantlab.core.settings import REPO

FORMAT = 1
PREFIX = "results"
STRATEGIES = REPO / "strategies"


class OutputError(QuantLabError):
    """一个策略这一天没产出结果（算法失败、没发出看法）。"""


@dataclass(frozen=True)
class LiveStrategy:
    id: str                         # 策略 ID = strategies/ 下的文件夹名，也是结果的路径
    dir: Path
    description: str = ""
    horizon: str = ""
    params: dict[str, str] = field(default_factory=dict)

    @property
    def version(self) -> str | None:
        return self.params.get("version")


def live_strategies(root: Path = STRATEGIES) -> list[LiveStrategy]:
    """strategies/<ID>/config.json 里写了 "live": true 的策略，按 ID 排。"""
    out = []
    for cfg in sorted(Path(root).glob("*/config.json")):
        c = json.loads(cfg.read_text(encoding="utf-8"))
        if c.get("live") is True:
            out.append(LiveStrategy(cfg.parent.name, cfg.parent, c.get("description", ""), c.get("horizon", ""),
                                    {str(k): str(v) for k, v in (c.get("parameters") or {}).items()}))
    return out


def path(strategy_id: str, day: date) -> str:
    return f"{PREFIX}/{strategy_id}/{day.isoformat()}.json"


def index_path(strategy_id: str) -> str:
    return f"{PREFIX}/{strategy_id}/index.json"


def read(root: str | Path, strategy_id: str, day: date) -> dict:
    from quantlab.data import mirror
    f = mirror.local_file(root, path(strategy_id, day))
    if not f.is_file():
        raise FileNotFoundError(f"{strategy_id} 在 {day} 没有结果（{path(strategy_id, day)}）")
    return json.loads(f.read_text(encoding="utf-8"))


def produce(settings, store, strategy: LiveStrategy, day: date, now: datetime | None = None) -> tuple[str, str]:
    """跑一天、写结果文件。返回 (state, 说明)：done = 新写了；skipped = 本地或桶里已经有了。
    算法失败或这一天没发出看法：抛 OutputError（流水线记成这一步失败，下次触发再试）。"""
    from quantlab.data import mirror

    root = Path(store.root)
    rel = path(strategy.id, day)
    target = mirror.local_file(root, rel)                   # 本地没有、桶里有：先下载下来
    if target.is_file():
        return "skipped", f"{rel} 已经有了"
    body = _run(settings, store, strategy, day, now)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    index = _update_index(root, strategy.id, body)
    mirror.upload(settings, target)
    mirror.upload(settings, index)
    up = sum(i["direction"] == "up" for i in body["insights"])
    return "done", f"{rel}：{len(body['insights'])} 条看法（up {up}），版本 {body['version']}"


def _run(settings, store, strategy: LiveStrategy, day: date, now: datetime | None) -> dict:
    from quantlab.engine.api import run_algorithm

    with tempfile.TemporaryDirectory(prefix="ql-out-") as tmp:
        run_dir = Path(tmp) / "run"
        r = run_algorithm(strategy.dir, store=store, start=day, end=day, live_mode=True, run_dir=run_dir,
                          objects_dir=Path(tmp) / "objects")
        if r.status != "completed":
            raise OutputError(f"{strategy.id} {day} 运行失败：{r.error}；日志最后几行：{_tail(run_dir)}")
        f = run_dir / "insights" / f"{day.isoformat()}.json"
        if not f.is_file():
            raise OutputError(f"{strategy.id} {day} 没有发出看法；日志最后几行：{_tail(run_dir)}")
        got = json.loads(f.read_text(encoding="utf-8"))
        params = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["params"]
    now = now or datetime.now(UTC)
    return {"format": FORMAT, "strategy": strategy.id, "version": params.get("version"), "as_of": day.isoformat(),
            "data_through": got["data_through"], "horizon": strategy.horizon,
            "generated_at": now.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "code_version": settings.code_version, "data_version": store.version, "params": params,
            "insights": got["insights"]}


def _update_index(root: Path, strategy_id: str, body: dict) -> Path:
    from quantlab.data import mirror
    f = mirror.local_file(root, index_path(strategy_id))
    index = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {"strategy": strategy_id, "days": []}
    days = sorted(set(index["days"]) | {body["as_of"]})
    index.update(days=days, latest=days[-1])
    if body["as_of"] == days[-1]:
        index["version"] = body["version"]
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return f


def _tail(run_dir: Path, n: int = 5) -> str:
    log = run_dir / "log.txt"
    if not log.is_file():
        return "（没有日志）"
    return " | ".join(log.read_text(encoding="utf-8").splitlines()[-n:])
