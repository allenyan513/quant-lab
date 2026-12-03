"""Daily results of the strategies: the platform's only output to the outside (2026-11-26).

The platform only says "who each strategy likes today, and how much". It does no grading, publishing or other business: whoever needs it reads the results by strategy ID and does the rest.

    output_strategies()                       strategies with outputs.enabled in strategies/*/config.json (engine/strategy_config.py):
                                              the daily pipeline runs them every day
    produce(settings, store, strategy, day)   run that day (engine live mode), wrap the views in a result file, write it into the data directory and upload it to the bucket;
                                              if it already exists it is not written again (written files never change)
    read(root, strategy_id, day)              read one day's result
    exists(root, strategy_id, day)            whether that day's result file is there (locally or in the bucket)
    read_index(root, strategy_id)             index.json of a strategy, re-read from the bucket on every call (it changes daily); None if there is none
    produce_history(settings, store, strategy, version, first, last)
                                              results of a past stretch for a version (backfilled before a version switch; ql admin results history)

What the bucket looks like:
    results/<strategy ID>/<date>.json      one per day, never changed once written
    results/<strategy ID>/index.json       {"strategy", "latest", "version", "days": [...]}: updated daily; readers look at it to know whether there is anything new
    results/<strategy ID>/history/<version>/<date>.json   past results of a version ("history": true), never changed once written
    results/<strategy ID>/history/<version>/index.json    {"strategy", "version", "days": [...], "first", "last"}
How to read from outside: GET <service>/files/results/<strategy ID>/<date>.json with the read-only token (quantlab/api/files.py).

Switching version (for example v5 -> v6): first run ql admin results history <ID> --version v6 --from <one year before the switch day> --to <the day before the switch day> (needs write access to the bucket,
.env.prod) to backfill the history, then change version in strategies/<ID>/config.json and merge into main. A reader that sees the version change on some day
reads history/<new version>/ and stores that stretch of history (not displayed, only so the chart on the stock page connects).
If the switch is a few days later than planned: run the same command again with --to moved to the day before the switch; days that already exist are skipped.

Result file (format 1):
    {"format": 1, "strategy": "long_12m", "version": "v5", "as_of": "2026-11-27", "data_through": "2026-11-26",
     "horizon": "12 个月", "generated_at": "...Z", "code_version": "...", "data_version": "...", "params": {...},
     "insights": [{"symbol", "sid", "direction": "up|down|flat", "period_days", "magnitude", "confidence",
                   "weight", "tag", "source_model"}, ...]}
The insights are the views the engine recorded for that day (insight_row in quantlab/engine/results.py); the platform does not process them further.
The history file format is the same plus "history": true; for the same version and the same day, the insights in history and in the daily result are identical (daily production is a single-day live run,
history is one backtest, the same algorithm, and it only sees data up to the previous trading day).
Ranking strategies (long_12m, short_7d): the ones that got a score are up, magnitude is the score (larger = more bullish); the ones without a score are flat, tag is the reason.
"""
from __future__ import annotations

import json
import logging
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path

from quantlab.contracts.errors import QuantLabError
from quantlab.core.settings import REPO

FORMAT = 1
PREFIX = "results"
STRATEGIES = REPO / "strategies"
log = logging.getLogger(__name__)


class OutputError(QuantLabError):
    """A strategy that produced no result for this day (the algorithm failed, or it gave no views)."""


@dataclass(frozen=True)
class OutputStrategy:
    id: str                         # strategy ID = folder name under strategies/, also the result path
    dir: Path
    description: str = ""
    horizon: str = ""               # as the result file writes it (format 1: "12 个月"), from outputs.horizon ("12m")
    params: dict[str, str] = field(default_factory=dict)

    @property
    def version(self) -> str | None:
        return self.params.get("version")


def output_strategies(root: Path = STRATEGIES) -> list[OutputStrategy]:
    """Strategies with outputs.enabled in strategies/<ID>/config.json, sorted by ID. A folder whose config.json is refused is
    left out with a warning (one teammate's typo must not stop everyone's results); tests/engine/test_strategy_config.py keeps
    every config.json in git readable, so main never has one."""
    from quantlab.engine import strategy_config
    good, bad = strategy_config.load_all(Path(root))
    for why in bad.values():
        log.warning("left out of the daily results: %s", why)
    return [OutputStrategy(c.name, Path(root) / c.name, c.description, c.outputs.horizon_text(), c.parameters)
            for c in good if c.outputs.enabled]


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


def exists(root: str | Path, strategy_id: str, day: date) -> bool:
    from quantlab.data import mirror
    return mirror.local_file(root, path(strategy_id, day)).is_file()


def read_index(root: str | Path, strategy_id: str) -> dict | None:
    from quantlab.data import mirror
    f = mirror.fresh_file(root, index_path(strategy_id))
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def produce(settings, store, strategy: OutputStrategy, day: date, now: datetime | None = None) -> tuple[str, str]:
    """Run one day and write the result file. Returns (state, detail): done = newly written; skipped = already there locally or in the bucket.
    Algorithm failed or no views for this day: raises OutputError (the pipeline records the step as failed and retries on the next trigger)."""
    from quantlab.data import mirror

    root = Path(store.root)
    rel = path(strategy.id, day)
    target = mirror.local_file(root, rel)                   # not local but in the bucket: download it first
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
    skipped: list[date] = field(default_factory=list)       # already there locally or in the bucket
    missing: list[date] = field(default_factory=list)       # the algorithm gave no views that day (mostly the features table lacks the day)


def produce_history(settings, store, strategy: OutputStrategy, version: str, first: date, last: date,
                    now: datetime | None = None) -> HistoryReport:
    """Results of version for every trading day from first to last, written to results/<ID>/history/<version>/ (never changed once written).
    Run through the engine as a backtest (daily grid), the same algorithm as the daily results. Days that already exist are skipped; days with no views are listed in missing
    (the features table's daily grid lacks that day: backfill with ql admin features build --grid D first).
    Refused outright when the local source of truth is the read-only entry point: the output could not be uploaded anyway."""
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


def _run(settings, store, strategy: OutputStrategy, first: date, last: date, now: datetime | None, *, live: bool,
         params: dict[str, str] | None = None) -> dict[date, dict]:
    """Run first to last (live = a single-day daily production run; otherwise one backtest) and return {date: result file content}, only for days that gave views.
    Algorithm failure raises OutputError; a live day that gives no views raises too."""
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


# -- command line: ql results --

def register(user, admin) -> None:
    user.add_parser("results", help="daily results: strategies with outputs on").add_subparsers(
        dest="results_command", required=True).add_parser("list", help="strategies with outputs on (outputs.enabled in config.json) and their current versions").set_defaults(func=_list)
    r = admin.add_parser("results", help="daily results: fill in a day, backfill history before a version change").add_subparsers(
        dest="results_command", required=True)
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


def _strategy(strategy_id: str) -> OutputStrategy:
    found = {s.id: s for s in output_strategies()}
    if strategy_id not in found:
        raise SystemExit(f"{strategy_id} has no daily outputs (strategies/<ID>/config.json needs \"outputs\": {{\"enabled\": true, ...}}). "
                         f"Strategies with outputs: {sorted(found)}")
    return found[strategy_id]


def _list(args, settings) -> int:
    for s in output_strategies():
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
              "backfill with ql admin features build --grid D first")
        return 1
    return 0
