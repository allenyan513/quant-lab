"""The real implementation of each pipeline step: a thin layer that puts the data update, features table, daily results and paper trading functions into Deps (daily.py).
Tests pass a fake Deps and do not use this file.
"""
from datetime import date
from functools import partial

from quantlab.core import db
from quantlab.core.settings import Settings
from quantlab.data import mirror, quality
from quantlab.data import update as data_update
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.features import api as features
from quantlab.features import coverage
from quantlab.live import outputs, paper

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
        df = features.with_month_rows(portal, features.build_features(portal, [as_of], grid="D"))   # also write a monthly grid for the first day of the month
        return features.write_features(store, df, note=f"features {as_of} (daily pipeline)")

    return Deps(settings=settings, connect=connect, open_store=open_store, updated_through=data_update.updated_through,
                update_data=update_data, record_checks=quality.record_checks, record_issues=quality.record_issues,
                has_features=has_features, build_features=build_features,
                output_strategies=outputs.output_strategies,
                has_result=lambda strategy, as_of: outputs.exists(settings.data_root, strategy.id, as_of),
                produce=partial(outputs.produce, settings),
                record_flags=quality.precompute_flags, record_coverage=coverage.precompute,
                # paper trading is laptop-only for now (paper.CLOUD): None = the pipeline has no paper step
                paper_strategies=paper.paper_strategies if paper.CLOUD else None,
                paper_has_day=(lambda strategy, as_of: paper.has_day(settings.data_root, strategy.id, as_of)) if paper.CLOUD else None,
                paper_step=partial(paper.step, settings) if paper.CLOUD else None,
                paper_close_off=(lambda: paper.close_off(settings, settings.data_root, paper.off_strategies())) if paper.CLOUD else None)
