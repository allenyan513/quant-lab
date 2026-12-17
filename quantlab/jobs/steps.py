"""The real implementation of each pipeline step: a thin layer that puts the data update, features table, and daily results functions into Deps (daily.py).
Tests pass a fake Deps and do not use this file.
"""
from datetime import date
from functools import partial

from quantlab.core.settings import Settings
from quantlab.data import mirror, quality
from quantlab.data import update as data_update
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.features import api as features
from quantlab.live import outputs

from .daily import Deps
from .runs import RunBook


def real_deps(settings: Settings) -> Deps:
    def open_store():
        # when there is a source of truth, first look at its CURRENT (data files are downloaded only when used). The pipeline holds the lock itself, so it may write: on commit it pushes to the source of truth
        mirror.ensure_fresh(settings, force=True)
        return Store(settings.data_root, writable=True)

    def update_data(store, day: date):
        return data_update.update(store, day, settings, quality.FileReviews(settings))

    def has_features(store, as_of: date) -> bool:
        return not DataPortal(store).features(on=as_of, grid="D", only_universe=False).empty

    def has_result(strategy, as_of: date) -> bool:
        # sync first: the watchdog calls this without open_store, and on a fresh instance the data directory has no master marker yet,
        # so a file that is only in the bucket looked missing (false deadline alerts on 2026-12-05 and 12-08)
        mirror.ensure_fresh(settings)
        return outputs.exists(settings.data_root, strategy.id, as_of)

    def build_features(store, as_of: date) -> str:
        portal = DataPortal(store)
        df = features.with_month_rows(portal, features.build_features(portal, [as_of], grid="D"))   # also write a monthly grid for the first day of the month
        return features.write_features(store, df, note=f"features {as_of} (daily pipeline)")

    return Deps(settings=settings, runs=RunBook(settings), open_store=open_store, updated_through=data_update.updated_through,
                update_data=update_data, record_checks=partial(quality.record_checks, settings),
                record_issues=partial(quality.record_issues, settings),
                has_features=has_features, build_features=build_features,
                output_strategies=outputs.output_strategies,
                has_result=has_result,
                produce=partial(outputs.produce, settings))
