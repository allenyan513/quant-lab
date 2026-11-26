"""The real implementation of each pipeline step: a thin layer that puts the data update, feature table and grade publishing functions into Deps (daily.py).
Tests pass a fake Deps and do not use this file.
"""
from datetime import date
from functools import partial

from quantlab import outputs
from quantlab.contracts.errors import QuantLabError
from quantlab.core import db
from quantlab.core.settings import Settings
from quantlab.data import mirror, quality
from quantlab.data import update as data_update
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.factors import api as factors
from quantlab.factors import coverage
from quantlab.sweetvaluelab import admin, companies
from quantlab.sweetvaluelab import job as grades_job
from quantlab.sweetvaluelab import scores as live

from .daily import Deps


def real_deps(settings: Settings) -> Deps:
    connect = partial(db.connect, settings.db_url())

    def open_store():
        # when there is a source of truth, first look at its CURRENT (data files are downloaded only when used). The pipeline holds the lock itself, so it may write: on commit it pushes to the source of truth
        mirror.ensure_fresh(settings, force=True)
        return Store(settings.data_root, writable=True)

    def update_data(store, day: date):
        return data_update.update(store, day, settings, quality.DbReviews(connect))

    def has_features(store, as_of: date) -> bool:
        return not DataPortal(store).features(on=as_of, grid="D", only_universe=False).empty

    def build_features(store, as_of: date) -> str:
        portal = DataPortal(store)
        df = factors.with_month_rows(portal, factors.build_features(portal, [as_of], grid="D"))   # also write a monthly grid for the first day of the month
        return factors.write_features(store, df, note=f"features {as_of} (daily pipeline)")

    def load_features(store, as_of: date):
        df = DataPortal(store, as_of).features(on=as_of, grid="D", only_universe=False)
        if df.empty:
            raise QuantLabError(f"features have no row for {as_of} (grid = D)")
        return df, df["known_date"].iloc[0].date()

    return Deps(settings=settings, connect=connect, open_store=open_store, updated_through=data_update.updated_through,
                update_data=update_data, record_checks=quality.record_checks, record_issues=quality.record_issues,
                has_features=has_features, build_features=build_features, load_features=load_features,
                plan=grades_job.plan, run_model=grades_job.run_model, on_day=admin.on_day,
                record_flags=quality.precompute_flags, record_companies=companies.precompute,
                record_coverage=coverage.precompute, record_scores=live.precompute,
                live_strategies=outputs.live_strategies, produce=partial(outputs.produce, settings))
