"""流水线每一步的真实现：薄薄一层，把数据更新、因子表、评级发布的函数装进 Deps（daily.py）。
测试里传假的 Deps，不用这个文件。
"""
from datetime import date
from functools import partial

from quantlab.contracts.errors import QuantLabError
from quantlab.core import db
from quantlab.core.settings import Settings
from quantlab.data import quality
from quantlab.data import update as data_update
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.factors import api as factors
from quantlab.products.grades import admin
from quantlab.products.grades import job as grades_job

from . import gcs
from .daily import Deps


def real_deps(settings: Settings) -> Deps:
    connect = partial(db.connect, settings.db_url())
    writer = gcs.install(settings)                 # 在桶上：写入走存储接口；本地：None

    def open_store():
        # 在桶上时 CURRENT 从存储接口读：刚提交的新版本，挂载的目录可能过几秒才看得见
        return Store(settings.data_root, writer.current() if writer else None)

    def update_data(store, day: date):
        return data_update.update(store, day, settings, quality.DbReviews(connect))

    def has_features(store, as_of: date) -> bool:
        return not DataPortal(store).features(on=as_of, grid="D", only_universe=False).empty

    def build_features(store, as_of: date) -> str:
        portal = DataPortal(store)
        df = factors.with_month_rows(portal, factors.build_features(portal, [as_of], grid="D"))   # 月初那天也写一份月度网格
        return factors.write_features(store, df, note=f"因子表 {as_of}（每日流水线）")

    def load_features(store, as_of: date):
        df = DataPortal(store, as_of).features(on=as_of, grid="D", only_universe=False)
        if df.empty:
            raise QuantLabError(f"因子表里没有 {as_of}（grid = D）")
        return df, df["known_date"].iloc[0].date()

    return Deps(settings=settings, connect=connect, open_store=open_store, updated_through=data_update.updated_through,
                update_data=update_data, record_checks=quality.record_checks, record_issues=quality.record_issues,
                has_features=has_features, build_features=build_features, load_features=load_features,
                plan=grades_job.plan, run_model=grades_job.run_model, on_day=admin.on_day)
