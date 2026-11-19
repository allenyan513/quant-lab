"""一次运行的产物（契约 K12）：run.json、log.txt、charts/<图名>.json、grades/<日期>.json。

run.json 开始时写 status: "running"，结束时写 completed 或 failed、统计、用时。
log.txt 一行一条："2024-03-01 09:00:00 [LOG] ..."，时刻是算法的时钟。
charts/ 在结束时写出：{"series": {"序列名": [[日期, 数值], ...]}}。
"""
from __future__ import annotations

import json
import math
import re
import secrets
import shutil
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Literal

GRADES_KEY = "stock_grades/backtest"      # 评级类算法回测里存评级的约定位置（M3 文档 9.3 节）
_DAY = re.compile(r"^\d{4}-\d{2}-\d{2}\.json$")


def new_run_id(now: datetime | None = None) -> str:
    """<UTC 时间>-<6 位随机>，例如 20261118T233105-9f3a2c（契约 K12）。"""
    now = now or datetime.now(UTC)
    return f"{now.astimezone(UTC):%Y%m%dT%H%M%S}-{secrets.token_hex(3)}"


def _utc(t: datetime) -> str:
    return t.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def peak_memory_mb() -> float:
    try:
        import resource
    except ImportError:                                   # Windows
        return float("nan")
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / 1024 / 1024 if sys.platform == "darwin" else rss / 1024


@dataclass(frozen=True)
class RunResult:
    """契约 K11。"""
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
    echo: bool = False                         # 日志同时打到标准输出（命令行用）
    statistics: dict[str, str] = field(default_factory=dict)
    charts: dict[str, dict[str, list]] = field(default_factory=dict)

    def __post_init__(self):
        self.run_dir = Path(self.run_dir)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self._started = datetime.now(UTC)
        self._log = open(self.run_dir / "log.txt", "a", encoding="utf-8", buffering=1)
        self._write_run("running")

    # —— 写 ——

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
            raise TypeError(f"plot 的数值要是数，收到 {value!r}") from None
        points = self.charts.setdefault(str(chart), {}).setdefault(str(series), [])
        points.append([day.isoformat(), v if math.isfinite(v) else None])

    def collect_grades(self, objects_dir: Path) -> int:
        """把回测里存下的 stock_grades/backtest/<日期>.json 复制到 run_dir/grades/。返回份数。"""
        src = Path(objects_dir) / GRADES_KEY
        files = sorted(p for p in src.glob("*.json") if _DAY.match(p.name)) if src.is_dir() else []
        if files:
            dst = self.run_dir / "grades"
            dst.mkdir(exist_ok=True)
            for p in files:
                shutil.copyfile(p, dst / p.name)
        return len(files)

    def finish(self, status: str, error: str | None = None, extra: dict[str, str] | None = None) -> RunResult:
        if self.charts:
            d = self.run_dir / "charts"
            d.mkdir(exist_ok=True)
            for name, series in self.charts.items():
                (d / f"{_safe(name)}.json").write_text(json.dumps({"series": series}, ensure_ascii=False),
                                                         encoding="utf-8")
        stats = {**self.statistics, **(extra or {})}
        seconds = (datetime.now(UTC) - self._started).total_seconds()
        stats.setdefault("用时", f"{seconds:.0f} 秒")
        mem = peak_memory_mb()
        if math.isfinite(mem):
            stats.setdefault("内存峰值", f"{mem:.0f} MB")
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
        tmp = self.run_dir / "run.json.tmp"
        tmp.write_text(json.dumps(run, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.run_dir / "run.json")

    def update_dates(self, start: date, end: date) -> None:
        """算法里写的起止日期生效时（run_algorithm 没传），改 run.json。"""
        self.start, self.end = start, end
        self._write_run("running")


def _safe(name: str) -> str:
    """图名当文件名：去掉路径分隔符。"""
    return re.sub(r"[\\/:*?\"<>|]", "_", name).strip() or "chart"
