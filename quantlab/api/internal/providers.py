"""要用到别的里程碑的地方，全部集中在这里。

和 M5 的 Deps 同一个思路：别的里程碑的模块在函数内部才导入。模块还没合并进来（或者缺了某个函数）时，
用到它的接口抛 Unavailable，返回 503 和一句中文说明，页面上显示"暂不可用"，其余功能照常。

    grades       M4 products.grades.store 的查询（某天的评级、对比、股票历史）
    grade_compare  M4 products.grades.compare：两次发布的对比报告（和 ql grades compare 同一份口径）
    admin        M4 的模型和角色：describe、set_primary、add_shadow、end_role（AdminError 变成 Rejected）
    launch       M5 K13 的 launch(kind, args, settings)：启动每日任务或回测任务
    job_status   M5 K13 的 status(execution, settings)
    quality      M1 data.quality：suspects、set_verdict、set_verdict_range、DbReviews
    data_update  M1 data.update：updated_through
    experiments  M2 research.experiments：find、get、trials、record_start、record_finish、new_run_id
    factors      M2 登记的因子：名字、出处、说明

测试和本地开发（dev.py）用 dataclasses.replace 换掉其中几样。
"""
import importlib
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any

from quantlab.core import NY
from quantlab.core.settings import REPO


class Unavailable(Exception):
    """这个功能依赖的模块还没有。接口返回 503 和一句中文说明。"""


class Rejected(Exception):
    """请求本身不对（日期和已有的角色冲突、确认的版本号不对……）。接口返回 400 和说明。"""


class Lazy:
    """按需导入一个模块。模块不在、或者没有要的那个名字时，抛 Unavailable（说明里写是哪个功能）。
    模块在、但它自己导入别的东西失败时照常报错：那是真的错，不是"还没合并"。"""

    def __init__(self, module: str, what: str):
        self._module, self._what = module, what

    def _load(self):
        try:
            return importlib.import_module(self._module)
        except ModuleNotFoundError as e:
            if e.name and (self._module == e.name or self._module.startswith(e.name + ".")):
                raise Unavailable(f"{self._what}暂不可用：{self._module} 还没有合并进来") from None
            raise

    def __getattr__(self, name: str):
        if name.startswith("_"):
            raise AttributeError(name)
        try:
            return getattr(self._load(), name)
        except AttributeError:
            raise Unavailable(f"{self._what}暂不可用：{self._module}.{name} 还没有") from None


def missing(what: str) -> Callable:
    """一个永远不可用的函数（测试"提供者不可用"、和还没做的功能用）。"""
    def call(*args, **kwargs):
        raise Unavailable(f"{what}暂不可用")
    return call


@dataclass
class Providers:
    open_store: Callable[[], Any]                       # () -> Store；数据目录不存在时给 None
    grades: Any
    admin: Any
    launch: Callable[[str, list[str]], str]             # (kind, args) -> 执行名
    job_status: Callable[[str], str]                    # 执行名 -> queued / running / succeeded / failed / unknown
    quality: Any
    data_update: Any
    experiments: Any
    factors: Callable[[], list[dict]]
    runs_root: Path                                     # 运行目录：<data_root>/runs
    strategies_root: Path = REPO / "strategies"
    now: Callable[[], datetime] = field(default=lambda: datetime.now(NY))     # 本地开发把它定在假数据的最后一天
    can_launch: Callable[[], bool] = field(default=lambda: True)               # 后台能不能发起任务（回测、重跑、补跑）

    grade_compare: Any = field(default_factory=lambda: Lazy("quantlab.products.grades.compare", "评级对比（M4）"))

    def today(self) -> date:
        return self.now().astimezone(NY).date()


def real_providers(settings, connect) -> Providers:
    def open_store():
        from quantlab.data.store import Store
        if not (settings.data_root / "CURRENT").exists():
            return None
        return Store(settings.data_root)

    jobs = Lazy("quantlab.jobs.launch", "在后台发起任务")

    def can_launch():
        """发起任务的模块（quantlab.jobs.launch）还没有：线上的每日任务在 GitHub Actions 里手动跑，回测在本机 ql backtest。"""
        import importlib.util
        return importlib.util.find_spec("quantlab.jobs.launch") is not None

    def launch(kind, args):
        return jobs.launch(kind, list(args), settings)

    def job_status(execution):
        return jobs.status(execution, settings)

    def factors():
        reg = Lazy("quantlab.factors.api", "因子库（M2）")
        reg.factor_names()                                   # 导入即登记
        from quantlab.factors.registry import FACTORS
        return [{"name": f.name, "source": f.source, "note": f.note, "quarters": f.quarters, "bars": f.bars}
                for f in FACTORS.values()]

    return Providers(open_store=open_store, grades=Lazy("quantlab.products.grades.store", "评级查询（M4）"),
                     admin=Admin(Lazy("quantlab.products.grades.admin", "模型管理（M4）")), launch=launch,
                     job_status=job_status, quality=Lazy("quantlab.data.quality", "数据复核（M1）"),
                     data_update=Lazy("quantlab.data.update", "数据更新（M1）"),
                     experiments=Lazy("quantlab.research.experiments", "实验登记（M2）"), factors=factors,
                     runs_root=settings.data_root / "runs", can_launch=can_launch)


class Admin:
    """M4 的 admin，把它的 AdminError 换成 Rejected（接口返回 400，不是 500）。"""

    def __init__(self, module):
        self._m = module

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        func = getattr(self._m, name)
        error = getattr(self._m, "AdminError", ())

        def call(*args, **kwargs):
            try:
                return func(*args, **kwargs)
            except error as e:
                raise Rejected(str(e)) from e
        return call
