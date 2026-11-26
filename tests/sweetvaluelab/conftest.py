"""Grade test helpers: register models, publish a day directly, fake models. Database and fake data directory
fixtures are in tests/conftest.py.

publish_day replaces the old tests' "fake QC + run the day's state machine to the end": the content the old
batch_lines built (T001..T250 by rank, ZZZ not found, YYY missing data) is built here directly with the same
grades.py, then goes through the real runs.start + publish.
"""
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pandas as pd
import pytest

from quantlab.core import runs
from quantlab.data import calendar
from quantlab.sweetvaluelab import admin, daily
from quantlab.sweetvaluelab.contracts import grades as contract
from quantlab.sweetvaluelab.publish import publish

D = date(2026, 11, 3)          # a Tuesday
D0 = date(2026, 11, 2)
UNIVERSE = "us_top3000_adv1m"


def register(conn, model_version, description, product="grades", model_file=None):
    """The old tests' admin.add_model(c, "v1", "1", 2, "qc", "ROIC"): schema 2, with today's parameters."""
    admin.add_model(conn, model_version, product, 2, UNIVERSE, description, model_file)


def body_for(as_of, model_version="v1", ranks=None, reasons=None, role=None, schema=2, data_through=None,
             generated_at=datetime(2026, 11, 3, 13, 20, tzinfo=UTC)):
    """Content matching the old conftest.batch_lines: same ranks, same ungraded reasons, also built with grades.py."""
    ranks = ranks if ranks is not None else {f"T{i:03d}": i for i in range(1, 251)}
    reasons = reasons if reasons is not None else {"ZZZ": "not_found", "YYY": "missing_data"}
    graded = contract.assign(pd.Series({t: -float(r) for t, r in ranks.items()}, dtype=float), schema=schema)
    return contract.payload(as_of, data_through or calendar.prev_session(as_of), model_version, UNIVERSE,
                            list(ranks) + list(reasons), graded, reasons, generated_at=generated_at, schema=schema,
                            role=role)


def publish_day(connect, as_of, model_version, role, product="grades", **kw):
    """Record a run and publish one day. Returns the result of publish."""
    body = body_for(as_of, model_version, role=role, **kw)
    with connect() as conn:
        run_id, _ = runs.start(conn, product, as_of, model_version, role, code_version="test")
        return publish(conn, product, body, run_id)


def fake_model(version="t1", factor="roic", product="grades", features=None, score=None):
    """A fake model: scores by one feature, missing_data where it can't."""
    def by_factor(x):
        s = x[factor].astype("float64")
        return s, {sid: "missing_data" for sid in s.index[s.isna()]}

    return SimpleNamespace(VERSION=version, PRODUCT=product, SCHEMA=2, UNIVERSE=UNIVERSE,
                           FEATURES=features or [factor], DESCRIPTION=f"fake model: scored by {factor}", score=score or by_factor)


@pytest.fixture
def small_limits(monkeypatch):
    """The fake data universe has only a few dozen stocks: lower validate's universe minimum to 1."""
    monkeypatch.setattr(daily, "MIN_UNIVERSE", 1)
