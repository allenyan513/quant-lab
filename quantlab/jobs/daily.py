"""每日流水线。

    ① 更新数据（data.update；② 检查在它提交之前自己跑）→ ③ 算评级日 D 的因子表 → 每日结果：每个上线的策略
    （strategies/*/config.json 里 live = true）跑这一天，结果写进桶里的 results/<策略ID>/<日期>.json（quantlab/outputs.py）
    → ④⑤ 每个评级产品的当前版本算一天并发布（products.grades.job 的 plan、run_model）

这里只管"按什么顺序调、失败了怎么办、记到哪"。每一步具体干什么是别的模块的函数，从 Deps 注入进来：
真实现在 steps.real_deps(settings)，测试里传假的。

为什么这样就够了：
- 幂等：每一步先看是不是已经做完了（数据更新到了、因子表里有 D、这个版本已经发布了），做完了就跳过。
  所以流水线可以随便重复触发。
- 重试：没有专门的重试逻辑。定时每 30 分钟触发一次，每次只做还没成功的那一步。
- 互斥：数据库里的一把锁。抢不到（上一次还在跑）就直接退出，状态 busy。
- 一个策略失败不影响别的策略：run_model 不抛异常。
- 当前版本失败：这次的状态是 failed，下一次触发再试。到点还没发布，由截止检查（watchdog.py）告警。
"""
import json
import time
from collections.abc import Callable, Sequence
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Literal

from quantlab.contracts.errors import DataCheckFailed, DataNotReady
from quantlab.core import NY, runs
from quantlab.core.db import advisory_lock
from quantlab.core.log import log
from quantlab.core.settings import Settings
from quantlab.data.calendar import grading_day, is_session, prev_session
from quantlab.sweetvaluelab.watchdog import PRODUCTS_WITH_PRIMARY

from . import alerts

PIPELINE_LOCK = 7_310_002            # 数据库里的一把锁：同一时刻只有一个流水线（也是写数据仓库的锁，维护任务用同一把）
NO_MODEL = "-"                       # 数据更新、算因子的运行记录里 model_version 填这个


@dataclass
class Deps:
    """流水线用到的一切。真实现在 steps.real_deps(settings)；测试里传假的。

    connect          () -> 数据库连接的上下文管理器（一个事务）
    open_store       () -> 数据目录的当前版本（每次调都重新读 CURRENT）
    updated_through  (store) -> 数据更新到了哪个交易日
    update_data      (store, day) -> UpdateReport（data.update；可能抛 DataNotReady、DataCheckFailed）
    record_checks    (conn, day, checks, data_version) -> None（写 data_checks）
    record_issues    (conn, issues) -> int（写 data_issues）
    has_features     (store, as_of) -> 因子表里有没有 as_of 这一天（grid = D）
    build_features   (store, as_of) -> 新的数据版本（factors.api 的 build_features + write_features）
    load_features    (store, as_of) -> (因子表的这一天，行索引 sid；data_through)
    plan             (conn, product, as_of, models, test) -> [{"model_version", "role", ...}]
    run_model        (connect, product, spec, as_of, features, data_through, *, ...) -> Step
    on_day           (conn, product, as_of) -> 这一天的当前版本（admin.on_day；截止检查用）
    record_flags     (conn, store) -> {种类: 行数}（quality.precompute_flags：后台复核页的可疑值先算好）；None = 不算
    record_companies (conn, store, as_of) -> 存了几只（grades.companies.precompute：评级表旁边的公司信息）；None = 不算
    record_coverage  (conn, store, as_of) -> 因子数（factors.coverage.precompute：因子库页的覆盖率）；None = 不算
    record_scores    (conn, store) -> 行数（research.live.precompute：答案刚揭晓的版本成绩）；None = 不算
    live_strategies  () -> 上线的策略（outputs.live_strategies）；None = 不出每日结果
    produce          (store, strategy, as_of) -> (state, 说明)（outputs.produce：跑一天、写结果文件）
    """
    settings: Settings
    connect: Callable[[], AbstractContextManager]
    open_store: Callable[[], Any]
    updated_through: Callable[[Any], date | None]
    update_data: Callable[[Any, date], Any]
    record_checks: Callable[..., None]
    record_issues: Callable[..., int]
    has_features: Callable[[Any, date], bool]
    build_features: Callable[[Any, date], str]
    load_features: Callable[[Any, date], tuple[Any, date]]
    plan: Callable[..., list[dict]]
    run_model: Callable[..., Any]
    on_day: Callable[..., list[dict]]
    now: Callable[[], datetime] = field(default=lambda: datetime.now(NY))
    record_flags: Callable[..., dict] | None = None
    record_companies: Callable[..., int] | None = None
    record_coverage: Callable[..., int] | None = None
    record_scores: Callable[..., int] | None = None
    live_strategies: Callable[[], list] | None = None
    produce: Callable[..., tuple[str, str]] | None = None


@dataclass
class Outcome:
    as_of: date                      # 评级日 D
    data_day: date                   # 用到哪一天的收盘（D 的前一个交易日）
    state: Literal["done", "waiting", "failed", "busy"]
    steps: list[dict]                # 每一步：{"name", "state", "detail", "seconds"}
    seconds: float = 0.0

    def exit_code(self) -> int:
        """done、waiting、busy = 0；failed = 1。"""
        return 1 if self.state == "failed" else 0

    def to_json(self) -> str:
        """结束时打印的一行（方便在 Cloud Run 的日志里搜 jobs.daily.outcome）。"""
        body = {"severity": "ERROR" if self.state == "failed" else "INFO", "message": "jobs.daily.outcome",
                **asdict(self)}
        return json.dumps(body, ensure_ascii=False, default=str)


def run(deps: Deps, as_of: date | None = None, products: Sequence[str] = ("grades",),
        models: Sequence[str] | None = None, test: bool = False, force: bool = False) -> Outcome:
    """跑一次流水线。as_of=None：给下一个交易日评级。
    as_of 是过去的日子：补跑那一天（数据一步会跳过，因子和评级按那天当时可知的数据算）。"""
    started = time.monotonic()
    as_of = as_of or grading_day(deps.now())
    if not is_session(as_of):
        raise ValueError(f"{as_of} is not a trading day")
    data_day = prev_session(as_of)
    steps: list[dict] = []

    def done(state):
        out = Outcome(as_of, data_day, state, steps, round(time.monotonic() - started, 1))
        log("jobs.daily.done", severity="ERROR" if state == "failed" else "INFO", as_of=as_of, state=state)
        return out

    with deps.connect() as lock_conn, advisory_lock(lock_conn, PIPELINE_LOCK) as got:
        if not got:
            log("jobs.daily.busy", as_of=as_of)
            return done("busy")
        log("jobs.daily.start", as_of=as_of, data_day=data_day, products=list(products), test=test, force=force)

        # ① 更新数据（含 ② 检查：update 在提交之前自己跑检查）
        state = _data_step(deps, data_day, steps)
        if state != "done":
            return done(state)
        _flags_step(deps, steps)

        # ③ 因子
        if not _features_step(deps, as_of, steps):
            return done("failed")
        _companies_step(deps, as_of, steps)
        _coverage_step(deps, as_of, steps)

        # 每日结果（平台的出口）：每个上线的策略跑这一天。失败了这次算失败，下次触发再试；不挡后面的评级
        failed = False if test else _results_step(deps, as_of, steps)

        # ④⑤ 评级和发布；⑥ 版本的成绩（放在最后：算不了也不耽误发布）
        failed = _grade_steps(deps, as_of, products, models, test, force, steps) or failed
        if not test:
            _scores_step(deps, steps)
        return done("failed" if failed else "done")


# —— 每一步 ——

def _data_step(deps: Deps, data_day: date, steps: list[dict]) -> Literal["done", "waiting", "failed"]:
    t0 = time.monotonic()
    store = deps.open_store()
    through = deps.updated_through(store)
    if through is not None and through >= data_day:
        _step(steps, "data", "skipped", f"already updated through {through}", t0)
        return "done"
    s = deps.settings
    with deps.connect() as conn:
        run_id, attempt = runs.start(conn, "data", data_day, NO_MODEL, "primary", code_version=s.code_version,
                                     data_version=store.version, execution=s.execution)
    log("jobs.daily.data.start", day=data_day, attempt=attempt, base=store.version)
    try:
        report = deps.update_data(store, data_day)
    except DataNotReady as e:                       # FMP 还没到齐：不算失败，不告警，下次触发再试
        _finish(deps, run_id, "data_not_ready", e)
        _step(steps, "data", "waiting", str(e), t0)
        return "waiting"
    except DataCheckFailed as e:                    # 阻断级检查不过：记下检查结果，告警，停在这里
        _save(deps, deps.record_checks, data_day, e.checks, None)
        if getattr(e, "issues", None):                # 没提交也记下发现的问题（同样的没处理问题不重复记）
            _save(deps, deps.record_issues, e.issues)
        _finish(deps, run_id, "data_check_failed", e)
        if not _failed_before(deps, data_day, "data_check_failed"):   # 每 30 分钟重试一次：同一天只告警一次
            alerts.fire("data_check_failed", f"Data checks for {data_day} failed: {_failed_checks(e.checks)}. "
                                             f"Data was not committed and grades will not be published. See .claude/rules/deploy.md")
        _step(steps, "data", "failed", str(e), t0)
        return "failed"
    except Exception as e:  # noqa: BLE001 —— 任何别的错误：记下来，下次触发再试
        _finish(deps, run_id, _error_kind(e), e)
        _step(steps, "data", "failed", f"{type(e).__name__}: {e}", t0)
        return "failed"
    _save(deps, deps.record_checks, data_day, report.checks, report.version)
    if getattr(report, "issues", None):
        _save(deps, deps.record_issues, report.issues)
    with deps.connect() as conn:
        runs.note(conn, run_id, data_version=report.version, data_through=report.day)
        runs.succeed(conn, run_id)
    warn = sum(1 for c in report.checks if not c.ok)
    _step(steps, "data", "done", f"version {report.version}; FMP {report.fmp_calls} calls, "
                                 f"{report.fmp_bytes / 1e6:.1f} MB; {warn} check(s) with warnings; "
                                 f"{len(getattr(report, 'issues', []) or [])} issue(s) to review", t0,
          fmp_calls=report.fmp_calls, fmp_bytes=report.fmp_bytes)
    return "done"


def _flags_step(deps: Deps, steps: list[dict]) -> None:
    """后台复核页的可疑值先算好存进库（data_flags），页面直接读，不用在冷的实例上现下载、现算。
    算不了只记一行日志：页面会自己现算，不影响评级。"""
    if deps.record_flags is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            got = deps.record_flags(conn, store)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.flags_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "suspects", "failed", f"{type(e).__name__}: {e} (grades not affected; the review page computes it on demand)", t0)
        return
    detail = ", ".join(f"{k} {n} rows" for k, n in got.items())
    _step(steps, "suspects", "done" if got else "skipped", f"suspect values for the review page computed: {detail}" if got else "already computed for this data", t0)


def _companies_step(deps: Deps, as_of: date, steps: list[dict]) -> None:
    """评级表旁边的公司名、行业、市值先算好存进库（company_snapshots），后台评级日页直接读。
    算不了只记一行日志：后台会自己现算，不影响评级。"""
    if deps.record_companies is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            n = deps.record_companies(conn, store, as_of)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.companies_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "companies", "failed", f"{type(e).__name__}: {e} (grades not affected; the console computes it on demand)", t0)
        return
    _step(steps, "companies", "done" if n else "skipped", f"company info for the grades table computed: {n} stocks" if n else "already computed for this day", t0)


def _scores_step(deps: Deps, steps: list[dict]) -> None:
    """答案刚揭晓的评级和真实涨跌对一遍，存进 version_scores（后台版本页的成绩）。算不了只记一行日志：明天接着算。"""
    if deps.record_scores is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            n = deps.record_scores(conn, store)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.scores_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "scores", "failed", f"{type(e).__name__}: {e} (grades not affected; continues tomorrow)", t0)
        return
    _step(steps, "scores", "done" if n else "skipped", f"version scores: {n} new rows" if n else "no newly revealed outcomes", t0)


def _coverage_step(deps: Deps, as_of: date, steps: list[dict]) -> None:
    """因子库页的覆盖率先算好存进库（factor_coverage）。算不了只记一行日志：后台会自己现算，不影响评级。"""
    if deps.record_coverage is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            n = deps.record_coverage(conn, store, as_of)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.coverage_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "coverage", "failed", f"{type(e).__name__}: {e} (grades not affected; the console computes it on demand)", t0)
        return
    _step(steps, "coverage", "done" if n else "skipped", f"factor coverage computed: {n} factors" if n else "no features yet", t0)


def _results_step(deps: Deps, as_of: date, steps: list[dict]) -> bool:
    """每个上线的策略跑这一天、写结果文件（已经有了就跳过）。返回"有没有失败"。"""
    if deps.live_strategies is None or deps.produce is None:
        return False
    t0 = time.monotonic()
    try:
        todo = deps.live_strategies()
        store = deps.open_store()
    except Exception as e:  # noqa: BLE001
        _step(steps, "results", "failed", f"{type(e).__name__}: {e}", t0)
        return True
    failed = False
    for strategy in todo:
        t0 = time.monotonic()
        try:
            state, detail = deps.produce(store, strategy, as_of)
        except Exception as e:  # noqa: BLE001 —— 一个策略失败不影响别的策略
            state, detail = "failed", f"{type(e).__name__}: {e}"
            failed = True
        _step(steps, f"results:{strategy.id}", state, detail, t0)
    return failed


def _features_step(deps: Deps, as_of: date, steps: list[dict]) -> bool:
    t0 = time.monotonic()
    store = deps.open_store()
    if deps.has_features(store, as_of):
        _step(steps, "features", "skipped", f"features already have {as_of}", t0)
        return True
    s = deps.settings
    with deps.connect() as conn:
        run_id, attempt = runs.start(conn, "features", as_of, NO_MODEL, "primary", code_version=s.code_version,
                                     data_version=store.version, execution=s.execution)
    log("jobs.daily.features.start", as_of=as_of, attempt=attempt, base=store.version)
    try:
        version = deps.build_features(store, as_of)
    except Exception as e:  # noqa: BLE001
        _finish(deps, run_id, "internal", e)
        _step(steps, "features", "failed", f"{type(e).__name__}: {e}", t0)
        return False
    with deps.connect() as conn:
        runs.note(conn, run_id, data_version=version)
        runs.succeed(conn, run_id)
    _step(steps, "features", "done", f"version {version}", t0)
    return True


def _grade_steps(deps, as_of, products, models, test, force, steps) -> bool:
    """每个策略的当前版本（或测试）算一天并发布。返回"有没有失败"。"""
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        features, data_through = deps.load_features(store, as_of)
    except Exception as e:  # noqa: BLE001
        _step(steps, "features:load", "failed", f"{type(e).__name__}: {e}", t0)
        return True
    s = deps.settings
    failed_primary = False
    for product in products:
        t0 = time.monotonic()
        try:
            with deps.connect() as conn:
                todo = deps.plan(conn, product, as_of, models, test)
        except Exception as e:  # noqa: BLE001 —— 比如 --models 里有没登记的版本
            _step(steps, f"{product}:plan", "failed", f"{type(e).__name__}: {e}", t0)
            failed_primary = True
            continue
        if not test and not any(spec["role"] == "primary" for spec in todo):
            if product in PRODUCTS_WITH_PRIMARY:
                _step(steps, f"{product}:plan", "failed", f"no current version for {as_of} (ql versions release)", t0)
                failed_primary = True
            elif not todo:                             # 还没上线的策略：没有当前版本就什么都不做
                _step(steps, f"{product}:plan", "skipped", f"no version released yet for {as_of}", t0)
        for spec in todo:
            t0 = time.monotonic()
            step = deps.run_model(deps.connect, product, spec, as_of, features, data_through,
                                  code_version=s.code_version, data_version=store.version,
                                  execution=s.execution, force=force)
            _step(steps, f"{product}:{step.model_version}", step.state, step.detail, t0, role=step.role, seq=step.seq)
            if step.state == "conflict":
                alerts.fire("conflict", f"{product} {as_of} {step.model_version} ({step.role}): the rerun differs from what was published; "
                                        f"not published. Published results never change; find the cause and publish a new version if a correction is needed")
            if step.state in ("failed", "conflict"):
                failed_primary = True
    return failed_primary


# —— 小工具 ——

def _failed_before(deps, day, kind) -> bool:
    """这一天的数据更新以前有没有以 kind 失败过（不算刚记下的这一次）。"""
    with deps.connect() as conn:
        n = conn.execute("select count(*) as n from job_runs where product = 'data' and as_of = %s and error_kind = %s",
                         (day, kind)).fetchone()["n"]
    return n > 1

def _step(steps, name, state, detail, t0, **extra):
    row = {"name": name, "state": state, "detail": detail, "seconds": round(time.monotonic() - t0, 1), **extra}
    steps.append(row)
    log("jobs.daily.step", severity="ERROR" if state in ("failed", "conflict") else "INFO", **row)


def _finish(deps, run_id, kind, error):
    with deps.connect() as conn:
        runs.finish(conn, run_id, "failed", kind, f"{type(error).__name__}: {error}")


def _save(deps, fn, *args):
    """写检查结果、待复核问题。写不进去（比如表还不存在）只记一行日志，不影响流水线。"""
    try:
        with deps.connect() as conn:
            fn(conn, *args)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.record_failed", severity="WARNING", what=getattr(fn, "__name__", str(fn)),
            error=f"{type(e).__name__}: {e}")


def _failed_checks(checks) -> str:
    bad = [c for c in checks if getattr(c, "level", "") == "block" and not getattr(c, "ok", True)]
    return "; ".join(f"{c.name} ({c.detail})" for c in bad) or "(no specific check)"


def _error_kind(e: Exception) -> str:
    """FMP 客户端的错误记成 fmp_error，别的记 internal。按类名判断（测试里的假 FMP 也认得）。"""
    return "fmp_error" if any(k.__name__.startswith("Fmp") for k in type(e).__mro__) else "internal"
