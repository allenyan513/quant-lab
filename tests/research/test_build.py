"""Building and writing the features table: table schema, point-in-time (truncation test), write then read back, command
line."""
from datetime import date

import pandas as pd
import pytest

from quantlab.cli import build_parser
from quantlab.data.schemas import FEATURE_BASE, TABLES
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.features.api import UNIVERSE_NAME, build_features, feature_names, month_starts, write_features
from quantlab.testing import cases as K

THREE = ["roic", "earnings_yield", "profit_stability"]


def truncate(store: Store, root, cutoff: date) -> Store:
    """Make a data directory "only up to the close of cutoff": every table keeps only rows with known_date <= cutoff
    (calendar by date),
    and securities whose delisting date is after cutoff count as not yet delisted. Used to verify the features table does
    not look at the future: what is computed on truncated data should equal what is computed on the full data.
    (This is test data-making, so it uses Store.read directly; the feature code itself only goes through DataPortal.)"""
    out = Store.init(root)
    txn = out.begin(f"truncate to {cutoff}")
    cut = pd.Timestamp(cutoff)
    for name in store.tables():
        if name == "features":
            continue
        df = store.read(name)
        if "known_date" in df.columns:
            df = df[df["known_date"] <= cut]
        else:
            df = df[df["date"] <= cut]
        if name == "securities":
            df = df.copy()
            df.loc[df["last_date"] > cut, "last_date"] = pd.NaT
        txn.write(name, df.reset_index(drop=True))
    txn.commit()
    return Store(root)


def test_names_and_universe_name():
    assert feature_names()[:3] == THREE
    assert UNIVERSE_NAME == "us_top3000_adv1m"


def test_matches_schema(monthly):
    assert list(monthly.columns) == FEATURE_BASE + feature_names()
    TABLES["features"].arrow(monthly)                            # no error means it matches the table schema
    assert not monthly.duplicated(["sid", "date", "grid"]).any()


def test_known_date_is_previous_session(monthly):
    for on, g in monthly.groupby("date"):
        assert (g["known_date"] == pd.Timestamp(cal.prev_session(on.date()))).all()
        assert (g["grid"] == "M").all()


def test_coverage_on_fake_data(monthly):
    u = monthly[monthly["in_universe"]]
    assert u.groupby("date").size().min() > 40
    assert u["roic"].notna().mean() > 0.8


@pytest.mark.guard
@pytest.mark.parametrize("cutoff", [K.RESTATED_KNOWN, K.LATE_KNOWN, date(2023, 9, 14)])
def test_truncated_data_gives_same_features(store, tmp_path, cutoff):
    """Point-in-time: truncate the data to the close of cutoff, then compute the rating dates up to the first trading
    day after cutoff.
    The result must equal, one by one, what is computed on the full data - that is, nothing after cutoff in the full
    data was used at all."""
    short = truncate(store, tmp_path / "short", cutoff)
    p_full, p_short = DataPortal(store), DataPortal(short)
    tomorrow = p_full.session_offset(cutoff, 1)
    dates = [*month_starts(p_full, date(cutoff.year - 1, 11, 1), cutoff), p_full.session_offset(cutoff, -1),
             cutoff, tomorrow]
    full = build_features(p_full, dates, grid="D")
    cut = build_features(p_short, dates, grid="D")
    assert full["date"].max() == pd.Timestamp(tomorrow)
    pd.testing.assert_frame_equal(full, cut)


def test_portal_as_of_does_not_matter(store):
    on = date(2023, 4, 3)
    a = build_features(DataPortal(store), [on])
    b = build_features(DataPortal(store, date(2023, 4, 3)), [on])
    pd.testing.assert_frame_equal(a, b)


def test_rejects_bad_dates(portal):
    with pytest.raises(ValueError, match="is after"):
        build_features(portal, [date(2025, 1, 3)])               # data ends 2024-12-31, so at most 2025-01-02 can be rated
    with pytest.raises(ValueError, match="not a trading day"):
        build_features(portal, [date(2024, 6, 1)])
    with pytest.raises(KeyError):
        build_features(portal, [date(2024, 6, 3)], names=["nope"])
    with pytest.raises(ValueError):
        build_features(portal, [date(2024, 6, 3)], grid="W")


def test_partial_names(portal):
    df = build_features(portal, [date(2024, 6, 3)], names=["roic"])
    assert list(df.columns) == FEATURE_BASE + ["roic"]


def test_write_then_read(fresh_store):
    p = DataPortal(fresh_store)
    days = [date(2024, 12, 30), date(2024, 12, 31), date(2025, 1, 2)]
    df = build_features(p, days, grid="D")
    before = fresh_store.version
    version = write_features(fresh_store, df, note="test")
    assert version != before
    back = DataPortal(Store(fresh_store.root))
    for d in days:
        got = back.features(on=d, grid="D", only_universe=False).reset_index()
        want = df[df["date"] == pd.Timestamp(d)].reset_index(drop=True)
        pd.testing.assert_frame_equal(got[want.columns], want, check_dtype=False)
    with pytest.raises(ValueError):
        write_features(fresh_store, df.iloc[:0])


def test_month_starts(portal):
    got = month_starts(portal, date(2020, 1, 15), date(2025, 3, 31))
    assert got[0] == date(2020, 2, 3)                            # the first trading day of January is before first, so it does not count
    assert date(2025, 1, 2) in got and date(2025, 2, 3) in got and got[-1] == date(2025, 3, 3)   # the future uses the NYSE calendar
    assert all(cal.prev_session(d).month != d.month for d in got)
    assert len(got) == 62


def _run(argv, root):
    args = build_parser().parse_args(argv)
    return args.func(args, Settings(data_root=root, code_version="test"))


def test_cli_build_one_day(fresh_store, capsys):
    assert _run(["admin", "features", "build", "--grid", "D", "--date", "2025-01-02"], fresh_store.root) == 0
    store = Store(fresh_store.root)
    assert store.version != fresh_store.version
    x = DataPortal(store).features(on=date(2025, 1, 2), grid="D")
    want = build_features(DataPortal(store), [date(2025, 1, 2)])
    assert len(x) == want["in_universe"].sum()
    assert "wrote 154 rows" in capsys.readouterr().out                       # 77 daily-grid rows + 77 monthly-grid rows on the first day of the month
    m = DataPortal(store).features(on=date(2025, 1, 2), grid="M", only_universe=False)
    d = DataPortal(store).features(on=date(2025, 1, 2), grid="D", only_universe=False)
    pd.testing.assert_frame_equal(m.drop(columns=["grid"]), d.drop(columns=["grid"]))   # monthly grid = the daily grid on the first day of the month


def test_cli_build_splits_by_year(fresh_store, capsys):
    """A range spanning years is committed in per-year segments: one data version per segment, and if it fails midway
    the earlier years are already written. Days that are not month starts get no monthly grid."""
    before = len(Store.versions(fresh_store.root))
    assert _run(["admin", "features", "build", "--grid", "D", "--from", "2024-12-30", "--to", "2025-01-02"], fresh_store.root) == 0
    assert len(Store.versions(fresh_store.root)) == before + 2
    out = capsys.readouterr().out
    assert "2024-12-30 to 2024-12-31" in out and "2025-01-02 to 2025-01-02" in out
    p = DataPortal(Store(fresh_store.root))
    assert p.features(on=date(2024, 12, 31), grid="M", only_universe=False).empty
    assert not p.features(on=date(2025, 1, 2), grid="M", only_universe=False).empty


def test_cli_only_keeps_other_columns(fresh_store):
    on = date(2024, 12, 31)
    old = DataPortal(fresh_store).features(on=on, grid="D", only_universe=False)
    assert _run(["admin", "features", "build", "--grid", "D", "--date", str(on), "--only", "roic"], fresh_store.root) == 0
    new = DataPortal(Store(fresh_store.root)).features(on=on, grid="D", only_universe=False)
    pd.testing.assert_series_equal(new["earnings_yield"], old["earnings_yield"])   # columns not computed are kept as they were
    assert new["roic"].notna().sum() > 40


def test_cli_monthly_range_and_dry_run(fresh_store, capsys):
    v = fresh_store.version
    assert _run(["admin", "features", "build", "--grid", "M", "--from", "2024-10-01", "--to", "2024-12-31", "--dry-run"],
                fresh_store.root) == 0
    out = capsys.readouterr().out
    assert "2024-10-01" in out and "2024-12-02" in out
    assert Store(fresh_store.root).version == v
    assert _run(["admin", "features", "build", "--grid", "M"], fresh_store.root) == 2   # no date given


def test_cli_list(capsys, tmp_path):
    assert _run(["admin", "features", "list"], tmp_path) == 0
    out = capsys.readouterr().out
    assert all(n in out for n in THREE)


def test_stage_then_push(fresh_store, capsys):
    """Large backfill: compute everything first and save to files (without writing the data directory), then push in one
    go, adding only one data version; years already computed are skipped on rerun."""
    stage = fresh_store.root.parent / "stage"
    before = len(Store.versions(fresh_store.root))
    argv = ["admin", "features", "build", "--grid", "D", "--from", "2024-12-30", "--to", "2025-01-02", "--stage", str(stage)]
    assert _run(argv, fresh_store.root) == 0
    assert sorted(f.name for f in stage.glob("*.parquet")) == ["D-2024.parquet", "D-2025.parquet"]
    assert len(Store.versions(fresh_store.root)) == before                         # nothing is written to the data directory while computing
    assert _run(argv, fresh_store.root) == 0 and "already built, skipped" in capsys.readouterr().out
    assert _run(["admin", "features", "push", str(stage)], fresh_store.root) == 0
    assert len(Store.versions(fresh_store.root)) == before + 1                     # pushed in one go: one version
    p = DataPortal(Store(fresh_store.root))
    d = p.features(on=date(2025, 1, 2), grid="D", only_universe=False)
    assert "rsi_14" in d.columns and len(p.features(on=date(2025, 1, 2), grid="M", only_universe=False)) == len(d)
    assert not p.features(on=date(2024, 12, 30), grid="D", only_universe=False).empty
