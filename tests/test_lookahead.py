"""Change everything that was not yet known; nothing a Context returns may move.

The test that catches look-ahead mechanically: if any Context method ever
used a row from after as_of, scrambling those rows would change its answer.
"""

import numpy as np
import pandas as pd
import pytest

from qf import Context
from qf.data import schema

AS_OF = pd.Timestamp("2024-06-28")


def scramble_future(df: pd.DataFrame, known: str, as_of: pd.Timestamp, rng) -> pd.DataFrame:
    df = df.copy()
    future = (df[known] > as_of).to_numpy()
    for c in df.columns:
        if c in (known, "sid", "date", "month", "month_end") or not pd.api.types.is_numeric_dtype(df[c]):
            continue
        if pd.api.types.is_bool_dtype(df[c]):
            df.loc[future, c] = ~df.loc[future, c].astype(bool)
        else:
            df[c] = df[c].astype(float)
            df.loc[future, c] = rng.normal(size=future.sum()) * 1e6
    return df


def answers(ctx: Context) -> dict[str, pd.DataFrame | pd.Series | pd.Index]:
    big = ctx.universe(min_mcap=10e9)
    return {
        "universe": ctx.universe(),
        "big": big,
        "mcap": ctx.mcap(big),
        "snapshot": ctx.monthly(["price", "mcap", "return_on_capital", "momentum_12_1"], big),
        "sue": ctx.latest("earnings", big, ["announced", "sue", "ear"], max_age_days=120),
        "statements": ctx.latest("statements", big, ["period_end", "netIncome", "totalAssets"]),
        "prices": ctx.prices(big, lookback=60),
        "returns": ctx.returns(big, lookback=60),
    }


@pytest.fixture(scope="module")
def scrambled(data):
    rng = np.random.default_rng(0)
    tables = {}
    for name, spec in schema.DATASETS.items():
        if spec.visible and spec.known and name != "calendar":
            tables[name] = scramble_future(data.table(name), spec.known, AS_OF, rng)
    return data.replace(**tables)


def test_scrambling_the_future_changes_nothing(data, scrambled):
    before, after = answers(Context(data, AS_OF)), answers(Context(scrambled, AS_OF))
    for k in before:
        b, a = before[k], after[k]
        if isinstance(b, pd.Index):
            assert b.equals(a), k
        elif isinstance(b, pd.Series):
            pd.testing.assert_series_equal(b, a, obj=k)
        else:
            pd.testing.assert_frame_equal(b, a, obj=k)


def test_scrambling_does_change_a_later_answer(data, scrambled):
    # The test above is only worth something if scrambling actually bites.
    later = AS_OF + pd.offsets.BDay(30)
    later = data.calendar.on_or_after(later)
    b = Context(data, later).prices(lookback=5)
    a = Context(scrambled, later).prices(lookback=5)
    assert not b.equals(a)


@pytest.mark.parametrize("module, cls", [("strategies.sue_large_caps", "SueLargeCaps"),
                                         ("strategies.roc_large_caps", "RocLargeCaps")])
def test_strategies_cannot_see_the_future(data, scrambled, module, cls):
    import importlib
    strat = getattr(importlib.import_module(module), cls)()
    before = strat.decide(Context(data, AS_OF))
    after = strat.decide(Context(scrambled, AS_OF))
    assert len(before) > 50
    pd.testing.assert_series_equal(before, after)


def test_the_quality_growth_screen_cannot_see_the_future(data, scrambled):
    # P15's screen holds ~30 names, too few for the test above; its eight
    # conditions on every $10B+ company are the stronger check.
    from strategies.quality_growth_screen import QualityGrowthScreen
    s = QualityGrowthScreen()
    ctx, ctx_s = Context(data, AS_OF), Context(scrambled, AS_OF)
    sids = s.universe(ctx)
    assert len(sids) > 500
    pd.testing.assert_frame_equal(s.conditions(ctx, sids), s.conditions(ctx_s, sids))
    before = s.decide(ctx)
    assert len(before) > 20
    pd.testing.assert_series_equal(before, s.decide(ctx_s))
