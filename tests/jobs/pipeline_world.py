"""A fake "world" for pipeline tests: data warehouse, feature table, model roles, publishing, all fakes in memory; run records are written to the real test database.

Every step of the pipeline is an injected function (quantlab.jobs.daily.Deps), so this does not import the data, factor or grade-publishing code.
"""
import threading
from dataclasses import dataclass
from datetime import date, datetime
from types import SimpleNamespace

from quantlab.core import NY
from quantlab.core.settings import Settings
from quantlab.jobs.daily import Deps

AS_OF = date(2026, 11, 20)          # Friday; the data must reach the 11-19 close
DATA_DAY = date(2026, 11, 19)


@dataclass
class FakeStep:                       # the same fields as products.grades.job.Step
    model_version: str
    role: str
    state: str
    detail: str = ""
    seq: int | None = None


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
        self.roles = {"grades": [{"model_version": "v5", "role": "primary"}]}     # each strategy's current version on this day
        self.results: dict[str, str] = {}                # model version -> state returned by run_model (default published)
        self.published: set[tuple] = set()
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

    def load_features(self, store, as_of):
        self.calls.append(f"load:{as_of}")
        return SimpleNamespace(empty=False), date(2026, 11, 19)

    def plan(self, conn, product, as_of, models, test):
        self.calls.append(f"plan:{product}")
        specs = [dict(s) for s in self.roles.get(product, []) if not models or s["model_version"] in models]
        if test:
            specs = [{"model_version": s["model_version"] + "-test", "role": "test"} for s in specs]
        return specs

    def run_model(self, connect, product, spec, as_of, features, data_through, *, code_version, data_version,
                  execution=None, force=False):
        version, role = spec["model_version"], spec["role"]
        key = (product, as_of, version)
        self.calls.append(f"model:{version}")
        if key in self.published and not force:
            return FakeStep(version, role, "skipped", "already published")
        state = self.results.get(version, "published")
        if state == "published":
            self.published.add(key)
            self.seq += 1
            return FakeStep(version, role, state, "", self.seq)
        return FakeStep(version, role, state, f"fake {state}")

    def on_day(self, conn, product, as_of):
        return [{"model_version": s["model_version"], "role": s["role"], "schema_version": 2,
                 "universe": "us_top3000_adv1m"} for s in self.roles.get(product, [])]


def make_deps(world: World, connect, now=None, settings=None) -> Deps:
    now = now or datetime(2026, 11, 19, 18, 30, tzinfo=NY)   # Thursday after the close -> rate Friday 11-20
    return Deps(settings=settings or Settings(data_root="/nonexistent", code_version="test", execution="exec-1"),
                connect=connect, open_store=world.open_store, updated_through=world.updated_through,
                update_data=world.update_data, record_checks=world.record_checks, record_issues=world.record_issues,
                has_features=world.has_features, build_features=world.build_features,
                load_features=world.load_features, plan=world.plan, run_model=world.run_model,
                on_day=world.on_day, now=lambda: now)


def alerts_in(text: str) -> list[str]:
    return [line for line in text.splitlines() if "QUANTLAB_ALERT" in line]
