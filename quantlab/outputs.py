"""策略每天的结果：平台给外面（比如 sweetvaluelab.com）的唯一出口（2026-11-26）。

平台只管"每个策略每天看好谁、多看好"，不做分档、发布这类业务：谁要用，谁按策略 ID 读结果自己做。

    live_strategies()                         strategies/*/config.json 里 "live": true 的策略：每日流水线每天跑它们
    produce(settings, store, strategy, day)   跑这一天（引擎的 live 模式），把看法包成结果文件，写进数据目录、传到桶里；
                                              已经有了就不再写（写了不改）
    read(root, strategy_id, day)              读一天的结果
    produce_history(settings, store, strategy, version, first, last)
                                              某个版本过去一段的结果（换版本之前补；ql results history）

桶里的样子：
    results/<策略ID>/<日期>.json      一天一份，写了不改
    results/<策略ID>/index.json       {"strategy", "latest", "version", "days": [...]}：每天更新，读的人看它就知道有没有新的
    results/<策略ID>/history/<版本>/<日期>.json   某个版本过去的结果（"history": true），写了不改
    results/<策略ID>/history/<版本>/index.json    {"strategy", "version", "days": [...], "first", "last"}
外面怎么读：GET <服务>/files/results/<策略ID>/<日期>.json，带只读令牌（quantlab/api/files.py）。

换版本（比如 v5 → v6）：先 ql results history <ID> --version v6 --from <切换日前一年> --to <切换日前一天>（要能写桶，
.env.prod）补好历史，再改 strategies/<ID>/config.json 的 version、合进 main。读的人看到某一天的 version 变了，
就去读 history/<新版本>/ 把那段历史存下（不显示，只为了个股页的走势连得上）。切换比预想的晚了几天：
同样的命令把 --to 改到切换前一天再跑一次，已经有的日子跳过。

结果文件（format 1）：
    {"format": 1, "strategy": "long_12m", "version": "v5", "as_of": "2026-11-27", "data_through": "2026-11-26",
     "horizon": "12 个月", "generated_at": "...Z", "code_version": "...", "data_version": "...", "params": {...},
     "insights": [{"symbol", "sid", "direction": "up|down|flat", "period_days", "magnitude", "confidence",
                   "weight", "tag", "source_model"}, ...]}
insights 就是引擎记下的那一天的看法（quantlab/engine/results.py 的 insight_row），平台不再加工。
历史的文件格式一样，多一个 "history": true；同一个版本、同一天，历史和每天的结果里的 insights 一样（每日生产是单日的 live，
历史是一段回测，同一个算法、同样只看得到前一个交易日为止的数据）。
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


def history_path(strategy_id: str, version: str, day: date) -> str:
    return f"{PREFIX}/{strategy_id}/history/{version}/{day.isoformat()}.json"


def history_index_path(strategy_id: str, version: str) -> str:
    return f"{PREFIX}/{strategy_id}/history/{version}/index.json"


def read(root: str | Path, strategy_id: str, day: date) -> dict:
    from quantlab.data import mirror
    f = mirror.local_file(root, path(strategy_id, day))
    if not f.is_file():
        raise FileNotFoundError(f"{strategy_id} has no result for {day} ({path(strategy_id, day)})")
    return json.loads(f.read_text(encoding="utf-8"))


def produce(settings, store, strategy: LiveStrategy, day: date, now: datetime | None = None) -> tuple[str, str]:
    """跑一天、写结果文件。返回 (state, 说明)：done = 新写了；skipped = 本地或桶里已经有了。
    算法失败或这一天没发出看法：抛 OutputError（流水线记成这一步失败，下次触发再试）。"""
    from quantlab.data import mirror

    root = Path(store.root)
    rel = path(strategy.id, day)
    target = mirror.local_file(root, rel)                   # 本地没有、桶里有：先下载下来
    if target.is_file():
        return "skipped", f"{rel} already exists"
    body = _run(settings, store, strategy, day, day, now, live=True)[day]
    _write(target, body)
    index = _update_index(root, strategy.id, body)
    mirror.upload(settings, target)
    mirror.upload(settings, index)
    up = sum(i["direction"] == "up" for i in body["insights"])
    return "done", f"{rel}: {len(body['insights'])} insights (up {up}), version {body['version']}"


@dataclass
class HistoryReport:
    written: list[date] = field(default_factory=list)
    skipped: list[date] = field(default_factory=list)       # 本地或桶里已经有了
    missing: list[date] = field(default_factory=list)       # 算法那一天没发出看法（多半是因子表里没有那一天）


def produce_history(settings, store, strategy: LiveStrategy, version: str, first: date, last: date,
                    now: datetime | None = None) -> HistoryReport:
    """version 这个版本在 first 到 last 每个交易日的结果，写进 results/<ID>/history/<version>/（写了不改）。
    用引擎回测一遍（每日网格），和每天的结果是同一个算法。已经有的日子跳过；没发出看法的日子记在 missing 里
    （因子表的每日网格没有那一天：先 ql features build --grid D 回补）。
    本机的正本是只读入口时直接拒绝：算出来也传不上去。"""
    from quantlab.data import calendar as cal
    from quantlab.data import mirror

    if mirror.read_only(settings):
        raise OutputError(f"the source of truth {settings.data_origin} is a read-only endpoint, so history cannot be written to the bucket: run with .env.prod")
    if last < first:
        raise OutputError(f"end day {last} is before start day {first}")
    root = Path(store.root)
    report = HistoryReport()
    todo = []
    for day in cal.sessions_between(first, last):
        if mirror.local_file(root, history_path(strategy.id, version, day)).is_file():
            report.skipped.append(day)
        else:
            todo.append(day)
    if not todo:
        return report
    bodies = _run(settings, store, strategy, todo[0], todo[-1], now, live=False, params={"version": version, "grid": "D"})
    written = []
    for day in todo:
        body = bodies.get(day)
        if body is None:
            report.missing.append(day)
            continue
        target = root / history_path(strategy.id, version, day)
        _write(target, {**body, "history": True})
        written.append(target)
        report.written.append(day)
    if written:
        index = _update_history_index(root, strategy.id, version, report.written)
        for f in written:
            mirror.upload(settings, f, log=lambda *_: None)
        mirror.upload(settings, index)
    return report


def _write(target: Path, body: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def _run(settings, store, strategy: LiveStrategy, first: date, last: date, now: datetime | None, *, live: bool,
         params: dict[str, str] | None = None) -> dict[date, dict]:
    """跑 first 到 last（live = 单日的每日生产；否则是一段回测），返回 {日期: 结果文件的内容}，只有发出了看法的日子。
    算法失败抛 OutputError；live 的那一天没发出看法也抛。"""
    from quantlab.engine.api import run_algorithm

    with tempfile.TemporaryDirectory(prefix="ql-out-") as tmp:
        run_dir = Path(tmp) / "run"
        r = run_algorithm(strategy.dir, store=store, start=first, end=last, live_mode=live, params=params,
                          run_dir=run_dir, objects_dir=Path(tmp) / "objects")
        span = f"{first}" if first == last else f"{first}..{last}"
        if r.status != "completed":
            raise OutputError(f"{strategy.id} {span} run failed: {r.error}; last lines of the log: {_tail(run_dir)}")
        got = {date.fromisoformat(f.stem): json.loads(f.read_text(encoding="utf-8"))
               for f in sorted((run_dir / "insights").glob("*.json"))}
        if live and first not in got:
            raise OutputError(f"{strategy.id} {first} emitted no insights; last lines of the log: {_tail(run_dir)}")
        used = json.loads((run_dir / "run.json").read_text(encoding="utf-8"))["params"]
    stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    return {day: {"format": FORMAT, "strategy": strategy.id, "version": used.get("version"), "as_of": day.isoformat(),
                  "data_through": g["data_through"], "horizon": strategy.horizon, "generated_at": stamp,
                  "code_version": settings.code_version, "data_version": store.version, "params": used,
                  "insights": g["insights"]}
            for day, g in got.items()}


def _update_history_index(root: Path, strategy_id: str, version: str, days: list[date]) -> Path:
    from quantlab.data import mirror
    f = mirror.local_file(root, history_index_path(strategy_id, version))
    index = json.loads(f.read_text(encoding="utf-8")) if f.is_file() else {
        "strategy": strategy_id, "version": version, "days": []}
    have = sorted(set(index["days"]) | {d.isoformat() for d in days})
    index.update(days=have, first=have[0], last=have[-1])
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
    return f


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
        return "(no log)"
    return " | ".join(log.read_text(encoding="utf-8").splitlines()[-n:])


# —— 命令行：ql results ——

def register(subparsers) -> None:
    r = subparsers.add_parser("results", help="daily results: live strategies, fill in a day, backfill history before a version change").add_subparsers(
        dest="results_command", required=True)
    r.add_parser("list", help="live strategies (live = true in config.json) and their current versions").set_defaults(func=_list)
    p = r.add_parser("produce", help="produce one day's result (what the daily pipeline does; skipped if it already exists)")
    p.add_argument("strategy", help="strategy ID, e.g. long_12m")
    p.add_argument("--date", type=date.fromisoformat, help="the day (YYYY-MM-DD); defaults to the next trading day that is due a result")
    p.set_defaults(func=_produce)
    h = r.add_parser("history", help="before a version change: backfill this version's results over a past period (results/<ID>/history/<version>/)")
    h.add_argument("strategy", help="strategy ID, e.g. long_12m")
    h.add_argument("--version", required=True, help="model version, e.g. v6")
    h.add_argument("--from", dest="first", type=date.fromisoformat, required=True, help="first day (inclusive)")
    h.add_argument("--to", dest="last", type=date.fromisoformat, required=True, help="last day (inclusive), usually the day before the switch")
    h.set_defaults(func=_history)


def _strategy(strategy_id: str) -> LiveStrategy:
    found = {s.id: s for s in live_strategies()}
    if strategy_id not in found:
        raise SystemExit(f"{strategy_id} is not a live strategy (strategies/<ID>/config.json needs \"live\": true). "
                         f"Live strategies: {sorted(found)}")
    return found[strategy_id]


def _list(args, settings) -> int:
    for s in live_strategies():
        print(f"{s.id}  version {s.version}  {s.horizon}  {s.description}")
    return 0


def _produce(args, settings) -> int:
    from quantlab.data import calendar as cal
    from quantlab.data.store import Store
    day = args.date or cal.grading_day()
    if not cal.is_session(day):
        print(f"{day} is not a trading day")
        return 1
    state, detail = produce(settings, Store(settings.data_root), _strategy(args.strategy), day)
    print(f"{state}: {detail}")
    return 0


def _history(args, settings) -> int:
    from quantlab.data.store import Store
    s = _strategy(args.strategy)
    print(f"Backfilling {s.id} {args.version} results for {args.first}..{args.last} (one engine backtest on the daily grid)...")
    rep = produce_history(settings, Store(settings.data_root), s, args.version, args.first, args.last)
    print(f"Wrote {len(rep.written)} days; {len(rep.skipped)} days already existed")
    if rep.missing:
        shown = ", ".join(str(d) for d in rep.missing[:10]) + ("..." if len(rep.missing) > 10 else "")
        print(f"No insights on {len(rep.missing)} days: {shown}. Most likely the daily grid of the features table lacks them: "
              "backfill with ql features build --grid D first")
        return 1
    return 0
