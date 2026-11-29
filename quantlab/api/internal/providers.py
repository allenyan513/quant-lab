"""The few things in the API that tests and local development (dev.py) replace: the data directory, "now", the run directory and the algorithm directory.
Other modules (data review, experiment registry, strategy registry, factor library, daily results) import them directly in their endpoint files.

    open_store       () -> current version of the data directory; None if the data directory is not built yet
    runs_root        run directory: <data_root>/runs
    strategies_root  algorithm files: strategies/
    now              () -> now (US Eastern). Local development sets it to the last day of the fake data
    launch_backtest  (run_id) -> error text or None: hand a queued cloud backtest to the runner. None = the default
                     (the runner service when QCLAB_RUNNER_URL is set, else a thread in this process); tests pass a fake

Tests and local development replace some of them with dataclasses.replace.
"""
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from quantlab.core import NY
from quantlab.core.settings import REPO


class Unavailable(Exception):
    """Something needed does not exist yet (e.g. the data directory is not built). The endpoint returns 503 and a one-line explanation."""


@dataclass
class Providers:
    open_store: Callable[[], Any]
    runs_root: Path
    strategies_root: Path = REPO / "strategies"
    now: Callable[[], datetime] = field(default=lambda: datetime.now(NY))
    launch_backtest: Callable[[str], str | None] | None = None

    def today(self) -> date:
        return self.now().astimezone(NY).date()


def real_providers(settings, connect) -> Providers:
    def open_store():
        from quantlab.data import mirror
        from quantlab.data.store import Store
        mirror.ensure_fresh(settings)              # there is a source of truth: if not checked within a minute, look at its CURRENT (data files are downloaded only when used)
        if not (settings.data_root / "CURRENT").exists():
            return None
        return Store(settings.data_root)

    return Providers(open_store=open_store, runs_root=settings.data_root / "runs")
