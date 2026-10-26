"""The visibility rule: known <= as_of, nothing else."""

import numpy as np
import pandas as pd
import pytest

from qf import Context
from qf.data import schema

AS_OFS = ["2019-06-28", "2022-12-30", "2026-02-27"]


def test_apple_january_release_waits_for_february(data, apple):
    # P10 STEP 4: Apple's 2026-01-29 release (EAR window closing on the 30th,
    # January's last session) is NOT used for January - February uses it.
    jan = Context(data, "2026-01-30").latest("earnings", [apple], ["announced"])
    feb = Context(data, "2026-02-27").latest("earnings", [apple], ["announced"])
    assert jan.loc[apple, "announced"] == pd.Timestamp("2025-10-30")
    assert feb.loc[apple, "announced"] == pd.Timestamp("2026-01-29")


@pytest.mark.parametrize("as_of", AS_OFS)
def test_every_visible_row_was_known(data, as_of):
    ctx = Context(data, as_of)
    for name, spec in schema.DATASETS.items():
        if spec.visible and spec.known:
            v = ctx.visible(name)
            assert (v[spec.known] <= ctx.as_of).all(), name
            later = data.table(name)[spec.known] > ctx.as_of
            assert len(v) == (~later).sum(), name


def test_simulator_datasets_are_refused(engine_data):
    ctx = Context(engine_data, "2024-06-28")
    for name, spec in schema.DATASETS.items():
        if not spec.visible:
            with pytest.raises(PermissionError):
                ctx.visible(name)


def test_after_close_filing_waits_a_session(data):
    s = data.table("statements")
    stamp = pd.to_datetime(s["known_at"])
    late = (stamp - stamp.dt.normalize()) > pd.Timedelta(hours=16)
    assert late.any()
    assert (s.loc[late, "known"] > stamp[late].dt.normalize()).all()
    assert (s.loc[~late, "known"] >= stamp[~late].dt.normalize()).all()


def test_not_a_session(data):
    with pytest.raises(ValueError):
        Context(data, "2026-01-31")


def test_snapshot_is_the_latest_month(data):
    ctx = Context(data, "2026-02-13")                  # mid-month: January's snapshot
    snap = ctx.monthly(["month_end"])
    assert (snap["month_end"] == pd.Timestamp("2026-01-30")).all()
    assert len(ctx.prices(lookback=5)) == 5
    assert ctx.prices(lookback=5).index[-1] == pd.Timestamp("2026-02-13")


def test_earnings_age_is_counted_from_the_announcement(data, apple):
    # Released 2026-01-29: 29 days old at 2026-02-27.
    ctx = Context(data, "2026-02-27")
    assert ctx.latest("earnings", [apple], ["sue"], max_age_days=28)[["sue"]].isna().all().all()
    assert np.isfinite(ctx.latest("earnings", [apple], ["sue"], max_age_days=29).loc[apple, "sue"])
