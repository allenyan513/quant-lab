"""A fake "world" for pipeline tests: data warehouse, features table, live strategies and their result files, all fakes in memory;
run records are written to the real test database.

Every step of the pipeline is an injected function (quantlab.jobs.daily.Deps), so this does not import the data, feature or engine code.
"""
import threading
from datetime import date, datetime
from types import SimpleNamespace

from quantlab.core import NY
from quantlab.core.settings import Settings
from quantlab.jobs.daily import Deps

AS_OF = date(2026, 11, 20)          # Friday; the data must reach the 11-19 close
DATA_DAY = date(2026, 11, 19)


class World:
    def __init__(self, through=date(2026, 11, 18)):
        self.calls: list[str] = []
        self.version = "v-0"
        self.through = through
        self.feature_days: set[date] = set()
        self.update_error: Exception | None = None     # the next update_data raises it (cleared after raising once)
        self.update_gate: threading.Event | None = None  # if set, wait on it (tests mutual exclusion)
        self.entered = threading.Event()
        self.build_error: Exception | None = None
        self.strategies = [SimpleNamespace(id="long_12m", version="v5"), SimpleNamespace(id="short_7d", version="short_v1")]
        self.broken: dict[str, Exception] = {}           # strategy id -> what its produce raises
        self.written: set[tuple] = set()                 # (strategy id, day) with a result file
        self.checks_saved: list[tuple] = []
        self.issues_saved: list[dict] = []
        self.seq = 100

    # -- the functions of Deps --

    def open_store(self):
        return SimpleNamespace(version=self.version)

    def updated_through(self, store):
        return self.through

    def update_data(self, store, day):
        self.calls.append(f"update:{day}")
        self.entered.set()
        if self.update_gate is not None:
            assert self.update_gate.wait(10), "test got stuck"
        if self.update_error is not None:
            e, self.update_error = self.update_error, None
            raise e
        self.through, self.version = day, f"v-data-{day}"
        checks = [SimpleNamespace(name="prices.coverage", level="block", ok=True, detail="99%"),
                  SimpleNamespace(name="cap.suspects", level="warn", ok=False, detail="2 suspicious values")]
        return SimpleNamespace(day=day, version=self.version, checks=checks, fmp_calls=42, fmp_bytes=3_000_000,
                               issues=[{"kind": "new_security", "sid": 9, "detail": {}}], rows={})

    def record_checks(self, conn, day, checks, version):
        self.checks_saved.append((day, version, [c.name for c in checks]))

    def record_issues(self, conn, issues):
        self.issues_saved += issues
        return len(issues)

    def has_features(self, store, as_of):
        return as_of in self.feature_days

    def build_features(self, store, as_of):
        self.calls.append(f"features:{as_of}")
        if self.build_error is not None:
            raise self.build_error
        self.feature_days.add(as_of)
        self.version = f"v-features-{as_of}"
        return self.version

    def output_strategies(self):
        return list(self.strategies)

    def has_result(self, strategy, as_of):
        return (strategy.id, as_of) in self.written

    def produce(self, store, strategy, as_of):
        self.calls.append(f"results:{strategy.id}")
        if strategy.id in self.broken:
            raise self.broken[strategy.id]
        if (strategy.id, as_of) in self.written:
            return "skipped", "already there"
        self.written.add((strategy.id, as_of))
        return "done", f"results/{strategy.id}/{as_of}.json: 3 insights (up 2), version {strategy.version}"


def make_deps(world: World, connect, now=None, settings=None) -> Deps:
    now = now or datetime(2026, 11, 19, 18, 30, tzinfo=NY)   # Thursday after the close -> grading day Friday 11-20
    return Deps(settings=settings or Settings(data_root="/nonexistent", code_version="test", execution="exec-1"),
                connect=connect, open_store=world.open_store, updated_through=world.updated_through,
                update_data=world.update_data, record_checks=world.record_checks, record_issues=world.record_issues,
                has_features=world.has_features, build_features=world.build_features,
                output_strategies=world.output_strategies, has_result=world.has_result, produce=world.produce,
                now=lambda: now)


def alerts_in(text: str) -> list[str]:
    return [line for line in text.splitlines() if "QUANTLAB_ALERT" in line]
