"""ModelScore: trains at each decision on what was known, reproduces P9."""

import numpy as np
import pandas as pd
import pytest

from qf import Context
from qf.research.ic import study
from qf.strategy.model import ModelScore, Ridge
from test_lookahead import AS_OF


def test_ridge_matches_least_squares():
    rng = np.random.default_rng(0)
    X = rng.normal(size=(200, 3))
    y = X @ [1.0, -2.0, 0.5] + 3 + rng.normal(scale=.1, size=200)
    m = Ridge(alpha=0.0).fit(X, y)
    ols = np.linalg.lstsq(np.column_stack([np.ones(200), X]), y, rcond=None)[0]
    assert m.intercept_ == pytest.approx(ols[0]) and m.coef_ == pytest.approx(ols[1:])
    assert np.abs(Ridge(alpha=1e6).fit(X, y).coef_).max() < 0.01          # a huge penalty: no slopes


@pytest.mark.parametrize("horizon, embargo", [(1, 0), (3, 1)])
def test_trains_only_on_labels_already_known(data, horizon, embargo):
    s = ModelScore(history_start="2022-01-01", min_train_months=6, horizon=horizon, embargo=embargo,
                   features=["return_on_capital", "size", "momentum_12_1"])
    ctx = Context(data, "2024-06-28")
    s.update(ctx, ctx.universe())
    fit = s.fits[-1]
    assert fit["last"] == pd.Period("2024-06", "M") - horizon - embargo
    assert fit["first"] == pd.Period("2022-01", "M")


def test_window_and_refit_schedule(data):
    s = ModelScore(history_start="2022-01-01", min_train_months=6, train_months=12, refit_every=2,
                   features=["return_on_capital", "size"])
    for day in data.calendar.month_ends("2024-01-01", "2024-04-30"):
        ctx = Context(data, day)
        s.update(ctx, ctx.universe())
    assert [f["as_of"].month for f in s.fits] == [1, 3]                    # refit every second decision
    assert all(f["months"] == 12 for f in s.fits)


def test_no_view_without_enough_history(data):
    s = ModelScore(history_start="2024-01-01", min_train_months=24)
    ctx = Context(data, "2024-06-28")
    assert s.decide(ctx) is None and not s.fits


def test_model_score_cannot_see_the_future(data):
    from test_lookahead import scramble_future
    from qf.data import schema
    rng = np.random.default_rng(0)
    tables = {name: scramble_future(data.table(name), spec.known, AS_OF, rng)
              for name, spec in schema.DATASETS.items() if spec.visible and spec.known and name != "calendar"}
    scrambled = data.replace(**tables)
    kw = dict(history_start="2021-01-01", min_train_months=12)
    before = ModelScore(**kw).decide(Context(data, AS_OF))
    after = ModelScore(**kw).decide(Context(scrambled, AS_OF))
    assert len(before) > 100
    pd.testing.assert_series_equal(before, after)


def test_reproduces_p9_ridge(engine_data):
    # P9.2 (output_linear.log): Ridge, 18 factors ranked in sector, 2023-01 .. 2026-08:
    # IC +0.0970, NW t 5.9, 75% of months positive. qf's own universe and labels here.
    t = study(ModelScore(), "2023-01-01", "2026-08-31", data=engine_data, register=False).table()
    print(f"\nModelScore: IC {t.loc['all', 'IC']:+.4f}, t {t.loc['all', 'NW t']:.1f}, "
          f"{t.loc['all', 'IC > 0']:.0%} positive")
    assert t.loc["all", "IC"] == pytest.approx(0.097, abs=0.005)
    assert t.loc["all", "NW t"] == pytest.approx(5.9, abs=0.6)
