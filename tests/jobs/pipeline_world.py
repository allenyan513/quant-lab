"""流水线测试用的假"世界"：数据仓库、因子表、模型角色、发布，全是内存里的假东西；运行记录写真的测试库。

流水线的每一步都是注入的函数（quantlab.jobs.daily.Deps），所以这里不导入数据、因子、评级发布的代码。
"""
import threading
from dataclasses import dataclass
from datetime import date, datetime
from types import SimpleNamespace

from quantlab.core import NY
from quantlab.core.settings import Settings
from quantlab.jobs.daily import Deps

AS_OF = date(2026, 11, 20)          # 周五；数据要到 11-19 的收盘
DATA_DAY = date(2026, 11, 19)


@dataclass
class FakeStep:                       # 和 products.grades.job.Step 同样的字段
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
        self.update_error: Exception | None = None     # 下一次 update_data 抛它（抛一次就清掉）
        self.update_gate: threading.Event | None = None  # 设了就等它（测互斥）
        self.entered = threading.Event()
        self.build_error: Exception | None = None
        self.roles = {"grades": [{"model_version": "v5", "role": "primary"}, {"model_version": "v4", "role": "shadow"}]}
        self.results: dict[str, str] = {}                # 模型版本 -> run_model 返回的状态（默认 published）
        self.published: set[tuple] = set()
        self.checks_saved: list[tuple] = []
        self.issues_saved: list[dict] = []
        self.seq = 100

    # —— Deps 的各个函数 ——

    def open_store(self):
        return SimpleNamespace(version=self.version)

    def updated_through(self, store):
        return self.through

    def update_data(self, store, day):
        self.calls.append(f"update:{day}")
        self.entered.set()
        if self.update_gate is not None:
            assert self.update_gate.wait(10), "测试卡住了"
        if self.update_error is not None:
            e, self.update_error = self.update_error, None
            raise e
        self.through, self.version = day, f"v-data-{day}"
        checks = [SimpleNamespace(name="prices.coverage", level="block", ok=True, detail="99%"),
                  SimpleNamespace(name="cap.suspects", level="warn", ok=False, detail="2 个可疑值")]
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
            return FakeStep(version, role, "skipped", "已经发布过")
        state = self.results.get(version, "published")
        if state == "published":
            self.published.add(key)
            self.seq += 1
            return FakeStep(version, role, state, "", self.seq)
        return FakeStep(version, role, state, f"假的 {state}")

    def on_day(self, conn, product, as_of):
        return [{"model_version": s["model_version"], "role": s["role"], "schema_version": 2,
                 "universe": "us_top3000_adv1m"} for s in self.roles.get(product, [])]


def make_deps(world: World, connect, now=None, settings=None) -> Deps:
    now = now or datetime(2026, 11, 19, 18, 30, tzinfo=NY)   # 周四收盘后 → 给周五 11-20 评级
    return Deps(settings=settings or Settings(data_root="/nonexistent", code_version="test", execution="exec-1"),
                connect=connect, open_store=world.open_store, updated_through=world.updated_through,
                update_data=world.update_data, record_checks=world.record_checks, record_issues=world.record_issues,
                has_features=world.has_features, build_features=world.build_features,
                load_features=world.load_features, plan=world.plan, run_model=world.run_model,
                on_day=world.on_day, now=lambda: now)


def alerts_in(text: str) -> list[str]:
    return [line for line in text.splitlines() if "QUANTLAB_ALERT" in line]
