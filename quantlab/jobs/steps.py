"""流水线每一步的真实现：薄薄一层，调别的里程碑的函数（docs/milestones/M5-cloud-ops.md 3.3）。

这是 M5 里唯一导入别的里程碑的文件，而且都在函数内部导入：别的里程碑没合并时，quantlab.jobs 照样能导入，
测试照样能跑。调用的都是契约里写的函数：

    M1  quantlab.data.update.update / updated_through、quantlab.data.quality.DbReviews / record_checks / record_issues（K10）
    M2  quantlab.factors.api.build_features / write_features（K6）
    M4  quantlab.products.grades.job.plan / run_model、quantlab.products.grades.admin.on_day（K8）
"""
from datetime import date
from functools import partial

from quantlab.contracts.errors import QuantLabError
from quantlab.core import db
from quantlab.core.settings import Settings
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store

from . import gcs
from .daily import Deps


def real_deps(settings: Settings) -> Deps:
    connect = partial(db.connect, settings.db_url())
    writer = gcs.install(settings)                 # 在桶上：写入走存储接口；本地：None

    def open_store():
        # 在桶上时 CURRENT 从存储接口读：刚提交的新版本，挂载的目录可能过几秒才看得见
        return Store(settings.data_root, writer.current() if writer else None)

    def updated_through(store):
        from quantlab.data.update import updated_through as real  # M1
        return real(store)

    def update_data(store, day: date):
        from quantlab.data.quality import DbReviews  # M1
        from quantlab.data.update import update
        return update(store, day, settings, DbReviews(connect))

    def record_checks(conn, day, checks, data_version):
        from quantlab.data.quality import record_checks as real  # M1
        real(conn, day, checks, data_version)

    def record_issues(conn, issues):
        from quantlab.data.quality import record_issues as real  # M1
        return real(conn, issues)

    def has_features(store, as_of: date) -> bool:
        return not DataPortal(store).features(on=as_of, grid="D", only_universe=False).empty

    def build_features(store, as_of: date) -> str:
        from quantlab.factors.api import build_features as build  # M2
        from quantlab.factors.api import with_month_rows, write_features
        portal = DataPortal(store)
        df = with_month_rows(portal, build(portal, [as_of], grid="D"))      # 月初那天也写一份月度网格
        return write_features(store, df, note=f"因子表 {as_of}（每日流水线）")

    def load_features(store, as_of: date):
        df = DataPortal(store, as_of).features(on=as_of, grid="D", only_universe=False)
        if df.empty:
            raise QuantLabError(f"因子表里没有 {as_of}（grid = D）")
        return df, df["known_date"].iloc[0].date()

    def plan(*args, **kwargs):
        from quantlab.products.grades.job import plan as real  # M4
        return real(*args, **kwargs)

    def run_model(*args, **kwargs):
        from quantlab.products.grades.job import run_model as real  # M4；I3 之后换成"跑算法"的版本
        return real(*args, **kwargs)

    def on_day(*args, **kwargs):
        from quantlab.products.grades.admin import on_day as real  # M4
        return real(*args, **kwargs)

    return Deps(settings=settings, connect=connect, open_store=open_store, updated_through=updated_through,
                update_data=update_data, record_checks=record_checks, record_issues=record_issues,
                has_features=has_features, build_features=build_features, load_features=load_features,
                plan=plan, run_model=run_model, on_day=on_day)
