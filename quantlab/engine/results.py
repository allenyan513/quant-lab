"""The products of a run: run.json, log.txt, charts/<chart name>.json, insights/<date>.json.

run.json is written with status: "running" at the start, and at the end with completed or failed, the statistics and the elapsed time;
a run that trained models (self.models.save, training.py) also has "training": one description per model, oldest first.
log.txt has one entry per line: "2024-03-01 09:00:00 [LOG] ...", the time being the algorithm's clock.
charts/ is written at the end: {"series": {"series name": [[date, value], ...]}}.
insights/ holds the insights the algorithm issues each day (emit_insights or the four-step framework's Alpha), one file per day, written when the day ends:
    {"as_of": "2024-03-01", "data_through": "2024-02-29",
     "insights": [{"symbol", "sid", "direction": "up|down|flat", "period_days", "magnitude", "confidence",
                   "weight", "tag", "source_model"}, ...]}
  data_through = the last trading day visible when the insights were issued. Daily production (quantlab/live/outputs.py) wraps this file and publishes it.
"""
from __future__ import annotations

import json
import math
import re
import secrets
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

INSIGHTS = "insights"                       # directory under the run directory for each day's insights


def new_run_id(now: datetime | None = None) -> str:
    """<UTC time>-<6 random chars>, e.g. 20261118T233105-9f3a2c."""
    now = now or datetime.now(UTC)
    return f"{now.astimezone(UTC):%Y%m%dT%H%M%S}-{secrets.token_hex(3)}"


def _utc(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def peak_memory_mb() -> float:
    try:
        import resource  # lazy: Unix only, absent on Windows
    except ImportError:                                   # Windows
        return float("nan")
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / 1024 / 1024 if sys.platform == "darwin" else rss / 1024


@dataclass(frozen=True)
class RunResult:
    """The result of a run."""
    run_id: str
    status: Literal["completed", "failed"]
    statistics: dict[str, str]
    run_dir: Path
    error: str | None = None


@dataclass
class Results:
    run_dir: Path
    run_id: str
    kind: str                                  # backtest / live
    name: str
    params: dict[str, str]
    start: date | None
    end: date | None
    data_version: str
    code_version: str = "dev"
    where: str = "local"
    echo: bool = False                         # log is also printed to stdout (for the command line)
    statistics: dict[str, str] = field(default_factory=dict)
    charts: dict[str, dict[str, list]] = field(default_factory=dict)
    insight_days: set[date] = field(default_factory=set)
    training: list[dict] = field(default_factory=list)    # one row per model saved by self.models.save (training.py)
    data: dict | None = None                   # which data the run read: Store.provenance() (version, created_at, sources)

    def __post_init__(self):
        self.run_dir = Path(self.run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._started = datetime.now(UTC)
        self._log = open(self.run_dir / "log.txt", "a", encoding="utf-8", buffering=1)  # noqa: SIM115 -- open for the run, closed in close()
        self._write_run("running")

    # -- Writing --

    def log(self, at: datetime, level: str, message) -> None:
        text = str(message).replace("\r", "")
        for line in text.split("\n") or [""]:
            row = f"{at:%Y-%m-%d %H:%M:%S} [{level}] {line}"
            self._log.write(row + "\n")
            if self.echo:
                print(row)

    def set_statistic(self, name: str, value) -> None:
        self.statistics[str(name)] = str(value)

    def plot(self, chart: str, series: str, day: date, value) -> None:
        try:
            v = float(value)
        except (TypeError, ValueError):
            raise TypeError(f"plot needs a number as its value, got {value!r}") from None
        points = self.charts.setdefault(str(chart), {}).setdefault(str(series), [])
        points.append([day.isoformat(), v if math.isfinite(v) else None])

    def save_insights(self, day: date, emitted: list) -> None:
        """The insights issued in one day ([(Insight, which day was visible), ...]) are written to insights/<date>.json. If already written that day, append."""
        if not emitted:
            return
        path = self.run_dir / INSIGHTS / f"{day.isoformat()}.json"
        body = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {
            "as_of": day.isoformat(), "data_through": None, "insights": []}
        seen = [s for _, s in emitted if s is not None]
        if seen:
            body["data_through"] = max(seen).isoformat()
        body["insights"].extend(insight_row(i) for i, _ in emitted)
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        self.insight_days.add(day)

    def finish(self, status: str, error: str | None = None, extra: dict[str, str] | None = None) -> RunResult:
        if self.charts:
            d = self.run_dir / "charts"
            d.mkdir(exist_ok=True)
            for name, series in self.charts.items():
                (d / f"{_safe(name)}.json").write_text(json.dumps({"series": series}, ensure_ascii=False),
                                                         encoding="utf-8")
        stats = {**self.statistics, **(extra or {})}
        seconds = (datetime.now(UTC) - self._started).total_seconds()
        stats.setdefault("Elapsed", f"{seconds:.0f} s")
        mem = peak_memory_mb()
        if math.isfinite(mem):
            stats.setdefault("Peak Memory", f"{mem:.0f} MB")
        self.statistics = stats
        self._write_run(status, error=error, finished=True)
        self._log.close()
        return RunResult(self.run_id, status, dict(stats), self.run_dir, error)

    def _write_run(self, status: str, error: str | None = None, finished: bool = False) -> None:
        run = {"run_id": self.run_id, "kind": self.kind, "name": self.name, "params": self.params,
               "start": self.start.isoformat() if self.start else None,
               "end": self.end.isoformat() if self.end else None,
               "code_version": self.code_version, "data_version": self.data_version, "where": self.where,
               "status": status, "started_at": _utc(self._started),
               "finished_at": _utc(datetime.now(UTC)) if finished else None,
               "statistics": self.statistics, "error": error}
        if self.data:
            run["data"] = self.data
        if self.training:
            run["training"] = self.training                   # only runs that trained a model have it
        tmp = self.run_dir / "run.json.tmp"
        tmp.write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.run_dir / "run.json")

    def update_dates(self, start: date, end: date) -> None:
        """When the start and end dates written in the algorithm take effect (not passed to run_algorithm), update run.json."""
        self.start, self.end = start, end
        self._write_run("running")


def _num(v):
    if v is None:
        return None
    v = float(v)
    return v if math.isfinite(v) else None


def insight_row(i) -> dict:
    """What one Insight looks like in the file. symbol is the ticker of that day."""
    return {"symbol": i.symbol.value, "sid": i.symbol.id.sid, "direction": i.direction.name.lower(),
            "period_days": round(i.period.total_seconds() / 86400, 4), "magnitude": _num(i.magnitude),
            "confidence": _num(i.confidence), "weight": _num(i.weight), "tag": i.tag, "source_model": i.source_model}


def _safe(name: str) -> str:
    """Chart name as the file name: strip path separators."""
    return re.sub(r"[\\/:*?\"<>|]", "_", name).strip() or "chart"
