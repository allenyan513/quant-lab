"""因子表的构建和写入（契约 K6）：表结构、时点（截断测试）、写入再读出、命令行。"""
from datetime import date

import pandas as pd
import pytest

from quantlab.cli import build_parser
from quantlab.contracts.schemas import FEATURE_BASE, TABLES
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.factors.api import UNIVERSE_NAME, build_features, factor_names, month_starts, write_features
from quantlab.testing import cases as K

THREE = ["roic", "earnings_yield", "profit_stability"]


def truncate(store: Store, root, cutoff: date) -> Store:
    """造一个"只到 cutoff 收盘为止"的数据目录：每张表只留 known_date <= cutoff 的行（calendar 按日期），
    证券的退市日在 cutoff 之后的当作还没退市。用来验证因子表不看未来：在截断的数据上算出来的应当和完整数据上的一样。
    （这是测试用的造数据，所以直接用 Store.read；因子代码本身只走 DataPortal。）"""
    out = Store.init(root)
    txn = out.begin(f"截断到 {cutoff}")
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
    assert factor_names()[:3] == THREE
    assert UNIVERSE_NAME == "us_top3000_adv1m"


def test_matches_schema(monthly):
    assert list(monthly.columns) == FEATURE_BASE + factor_names()
    TABLES["features"].arrow(monthly)                            # 不报错就是符合表结构
    assert not monthly.duplicated(["sid", "date", "grid"]).any()


def test_known_date_is_previous_session(monthly):
    for on, g in monthly.groupby("date"):
        assert (g["known_date"] == pd.Timestamp(cal.prev_session(on.date()))).all()
        assert (g["grid"] == "M").all()


def test_coverage_on_fake_data(monthly):
    u = monthly[monthly["in_universe"]]
    assert u.groupby("date").size().min() > 40
    assert u["roic"].notna().mean() > 0.8


def test_same_as_fixture_placeholder(store, monthly):
    """M0 的假数据里自带一份按同样规则写的占位因子表（独立的另一份实现）。两边应当逐个相等；
    只有 adv_60d 有极小的差别：占位实现用的是取整之前的成交量。"""
    fx = DataPortal(store).table("features", where="grid = 'M'")
    m = monthly.merge(fx, on=["sid", "date", "grid"], suffixes=("", "_fx"), how="outer", indicator=True)
    assert (m["_merge"] == "both").all()
    for c in ["symbol", "company_id", "universe_rank", "in_universe", "stmt_age_days", "known_date"]:
        a, b = m[c].astype(object), m[c + "_fx"].astype(object)
        assert ((a == b) | (pd.isna(a) & pd.isna(b))).all(), c
    for c in ["price", "market_cap"]:
        pd.testing.assert_series_equal(m[c], m[c + "_fx"], check_names=False, rtol=1e-12)
    pd.testing.assert_series_equal(m["adv_60d"], m["adv_60d_fx"], check_names=False, rtol=1e-4)
    # 两家非美元报表的公司：占位实现已经按汇率换成美元（M2 文档 11.1 节），M2 还没有（等 M1 回填汇率），
    # 所以先不比它们，只确认差别正是"还没换算"。M2 换算以后去掉这一段，四行一起比。
    usd = ~m["sid"].isin([K.FOREIGN, K.CURRENCY_SWITCH])
    for c in THREE:
        pd.testing.assert_series_equal(m.loc[usd, c], m.loc[usd, c + "_fx"], check_names=False, rtol=1e-12)
    foreign = m[m["sid"] == K.FOREIGN]
    assert foreign["earnings_yield"].isna().all() and foreign["earnings_yield_fx"].notna().any()
    for c in ("roic", "profit_stability"):                       # 单一币种：比率不受换算影响
        pd.testing.assert_series_equal(foreign[c], foreign[c + "_fx"], check_names=False, rtol=1e-12)


@pytest.mark.parametrize("cutoff", [K.RESTATED_KNOWN, K.LATE_KNOWN, date(2023, 9, 14)])
def test_truncated_data_gives_same_features(store, tmp_path, cutoff):
    """时点：把数据截到 cutoff 收盘为止，再算 cutoff 之后第一个交易日及以前的评级日。
    结果必须和用完整数据算的逐个相等——也就是说，完整数据里 cutoff 之后的东西一点都没用上。"""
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
    with pytest.raises(ValueError, match="晚于"):
        build_features(portal, [date(2025, 1, 3)])               # 数据到 2024-12-31，最多给 2025-01-02 评级
    with pytest.raises(ValueError, match="不是交易日"):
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
    version = write_features(fresh_store, df, note="测试")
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
    assert got[0] == date(2020, 2, 3)                            # 1 月的第一个交易日在 first 之前，不算
    assert date(2025, 1, 2) in got and date(2025, 2, 3) in got and got[-1] == date(2025, 3, 3)   # 未来用纽交所日历
    assert all(cal.prev_session(d).month != d.month for d in got)
    assert len(got) == 62


def _run(argv, root):
    args = build_parser().parse_args(argv)
    return args.func(args, Settings(data_root=root, code_version="test"))


def test_cli_build_one_day(fresh_store, capsys):
    assert _run(["features", "build", "--grid", "D", "--date", "2025-01-02"], fresh_store.root) == 0
    store = Store(fresh_store.root)
    assert store.version != fresh_store.version
    x = DataPortal(store).features(on=date(2025, 1, 2), grid="D")
    want = build_features(DataPortal(store), [date(2025, 1, 2)])
    assert len(x) == want["in_universe"].sum()
    assert "已写入" in capsys.readouterr().out


def test_cli_only_keeps_other_columns(fresh_store):
    on = date(2024, 12, 31)
    old = DataPortal(fresh_store).features(on=on, grid="D", only_universe=False)
    assert _run(["features", "build", "--grid", "D", "--date", str(on), "--only", "roic"], fresh_store.root) == 0
    new = DataPortal(Store(fresh_store.root)).features(on=on, grid="D", only_universe=False)
    pd.testing.assert_series_equal(new["earnings_yield"], old["earnings_yield"])   # 没算的列原样保留
    assert new["roic"].notna().sum() > 40


def test_cli_monthly_range_and_dry_run(fresh_store, capsys):
    v = fresh_store.version
    assert _run(["features", "build", "--grid", "M", "--from", "2024-10-01", "--to", "2024-12-31", "--dry-run"],
                fresh_store.root) == 0
    out = capsys.readouterr().out
    assert "2024-10-01" in out and "2024-12-02" in out
    assert Store(fresh_store.root).version == v
    assert _run(["features", "build", "--grid", "M"], fresh_store.root) == 2   # 没给日期


def test_cli_list(capsys, tmp_path):
    assert _run(["features", "list"], tmp_path) == 0
    out = capsys.readouterr().out
    assert all(n in out for n in THREE)
