"""时点读取：时钟、每种数据的可见性、复权。"""
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd
import pytest

from quantlab.contracts.errors import NotVisible
from quantlab.contracts.schemas import TABLES
from quantlab.data.portal import DataPortal
from quantlab.testing import cases as K


def ts(d):
    return pd.Timestamp(d)


# —— 时钟 ——

@pytest.mark.parametrize("as_of, visible", [
    (datetime(2024, 7, 2, 9, 0), date(2024, 7, 1)),          # 交易日开盘前：看不到当天
    (datetime(2024, 7, 2, 15, 59), date(2024, 7, 1)),        # 收盘前一分钟
    (datetime(2024, 7, 2, 16, 0), date(2024, 7, 2)),         # 收盘：看得到
    (date(2024, 7, 2), date(2024, 7, 1)),                    # 只给日期 = 这一天的 00:00
    (datetime(2024, 7, 3, 13, 0), date(2024, 7, 3)),         # 半日市 13:00 收盘
    (datetime(2024, 7, 3, 12, 59), date(2024, 7, 2)),
    (datetime(2024, 7, 4, 12, 0), date(2024, 7, 3)),         # 假日：看到前一个交易日
    (datetime(2024, 7, 6, 12, 0), date(2024, 7, 5)),         # 周六：看到周五
    (date(2030, 1, 1), date(2024, 12, 31)),                  # 数据之后：看到最后一天
    (date(2019, 1, 2), date.min),                            # 数据第一天的开盘前：什么都看不到
    (None, date(2024, 12, 31)),                              # 研究：全部可见
])
def test_clock(store, as_of, visible):
    assert DataPortal(store, as_of).visible_through == visible


def test_clock_converts_time_zones(store):
    assert DataPortal(store, datetime(2024, 7, 2, 20, 0, tzinfo=UTC)).visible_through == date(2024, 7, 2)    # 美东 16:00
    assert DataPortal(store, datetime(2024, 7, 2, 19, 59, tzinfo=UTC)).visible_through == date(2024, 7, 1)


def test_point_in_time_property(store):
    """随机抽时刻，每张可见的表读出来的每一行都满足 known_date <= visible_through。"""
    rng = np.random.default_rng(7)
    days = store.read("calendar")["date"]
    for _ in range(25):
        day = days.iloc[int(rng.integers(1, len(days)))].date()
        p = DataPortal(store, datetime(day.year, day.month, day.day, int(rng.integers(0, 24))))
        limit = ts(p.visible_through)
        for name, spec in TABLES.items():
            if not spec.visible:
                continue
            got = p.table(name)
            gate = "known_date" if "known_date" in got else "date"
            assert (got[gate] <= limit).all(), (name, day)
        assert (p.prices(fields=("close",)).index.get_level_values("date") <= limit).all()
        assert (p.statements(last=40)["known_date"] <= limit).all()
        assert (p.market_cap()["date"] <= limit).all()
        f = p.features(on=None, grid="M", only_universe=False)
        assert f.empty or (f["known_date"] <= limit).all()


def test_at_behaves_like_a_new_portal(store, portal):
    when = datetime(2022, 6, 15, 10, 0)
    a, b = portal.at(when), DataPortal(store, when)
    assert a.visible_through == b.visible_through == date(2022, 6, 14)
    pd.testing.assert_frame_equal(a.prices([K.SPLIT_4_FOR_1, K.SPY], bars=30), b.prices([K.SPLIT_4_FOR_1, K.SPY], bars=30))
    pd.testing.assert_frame_equal(a.statements([K.RESTATED]), b.statements([K.RESTATED]))
    pd.testing.assert_frame_equal(a.securities(), b.securities())
    pd.testing.assert_frame_equal(a.features(), b.features())
    assert portal.visible_through == date(2024, 12, 31)      # 原来的对象不受影响


def test_hidden_tables_are_refused(portal):
    with pytest.raises(NotVisible):
        portal.table("delistings")
    with pytest.raises(KeyError):
        portal.table("没有这张表")


# —— 日历 ——

def test_sessions_and_offsets(store):
    p = DataPortal(store, date(2024, 7, 9))
    assert p.sessions(date(2024, 7, 1))[-3:] == [date(2024, 7, 3), date(2024, 7, 5), date(2024, 7, 8)]
    assert p.sessions(date(2024, 7, 1), date(2024, 7, 3)) == [date(2024, 7, 1), date(2024, 7, 2), date(2024, 7, 3)]
    assert p.session_offset(date(2024, 7, 5), -1) == date(2024, 7, 3)
    assert p.session_offset(date(2024, 7, 4), -1) == date(2024, 7, 3)       # d 不是交易日也行
    assert p.session_offset(date(2024, 7, 3), 1) == date(2024, 7, 5)
    assert p.session_offset(date(2024, 7, 3), 0) == date(2024, 7, 3)
    assert p.session_offset(date(2024, 12, 31), 1) == date(2025, 1, 2)      # 超出数据：用纽交所的日历
    assert p.session_offset(date(2024, 12, 30), 3) == date(2025, 1, 3)
    assert p.session_offset(date(2025, 1, 2), -1) == date(2024, 12, 31)
    assert p.session_offset(date(2025, 1, 10), -2) == date(2025, 1, 7)      # 1 月 9 日休市（国家哀悼日）
    assert p.session_offset(date(2019, 1, 2), -1) == date(2018, 12, 31)     # 早于数据：也用纽交所的日历


# —— 证券 ——

def test_securities_and_symbols_follow_the_clock(store):
    before, after = DataPortal(store, date(2021, 5, 28)), DataPortal(store, date(2021, 6, 2))
    assert before.symbols([K.RENAMED]).iloc[0] == K.OLD_SYMBOL and after.symbols([K.RENAMED]).iloc[0] == "NEWN"
    assert before.sids([K.OLD_SYMBOL])[K.OLD_SYMBOL] == K.RENAMED and "NEWN" not in before.sids(["NEWN"])
    assert after.sids(["NEWN"])["NEWN"] == K.RENAMED and K.OLD_SYMBOL not in after.sids([K.OLD_SYMBOL])
    assert K.IPO not in DataPortal(store, date(2023, 8, 31)).securities().index      # 还没上市：不存在
    assert K.IPO in DataPortal(store, date(2023, 9, 5)).securities().index
    p = DataPortal(store)
    assert p.symbols([K.CLASS_B], "fmp").iloc[0] == "XYZ-B" and p.symbols([K.CLASS_B]).iloc[0] == "XYZ.B"
    assert p.sids(["XYZ.B", "SPY", "没有"]).to_dict() == {"XYZ.B": K.CLASS_B, "SPY": K.SPY}
    assert p.sids(["XYZ-B"], "fmp")["XYZ-B"] == K.CLASS_B


# —— 价格和复权 ——

def test_prices_shape_and_range(portal):
    px = portal.prices([K.SPY, K.SPLIT_4_FOR_1], fields=("close", "volume"), first=date(2024, 7, 1), last=date(2024, 7, 8))
    assert px.index.names == ["sid", "date"] and list(px.columns) == ["close", "volume"]
    assert len(px) == 10 and px.index.is_monotonic_increasing
    bars = portal.prices([K.SPY], bars=60, adjust="raw")
    assert len(bars) == 60 and bars.index.get_level_values("date")[-1] == ts("2024-12-31")
    assert len(portal.prices([K.SPY], bars=1)) == 1
    assert portal.prices([999999]).empty
    with pytest.raises(ValueError):
        portal.prices([K.SPY], adjust="不对")


def test_split_adjustment_is_continuous(portal):
    day = ts(K.SPLIT_DATE)
    raw = portal.prices([K.SPLIT_4_FOR_1], adjust="raw")["close"].droplevel("sid")
    adj = portal.prices([K.SPLIT_4_FOR_1], adjust="split")["close"].droplevel("sid")
    total = portal.prices([K.SPLIT_4_FOR_1], adjust="total")["close"].droplevel("sid")
    i = raw.index.get_loc(day)
    assert raw.iloc[i] / raw.iloc[i - 1] < 0.3                       # 原始价有跳变
    assert 0.9 < adj.iloc[i] / adj.iloc[i - 1] < 1.1                 # 复权后是连续的
    assert adj.iloc[i - 1] == pytest.approx(raw.iloc[i - 1] / 4)     # 拆股前的价格除以 4
    assert adj.iloc[-1] == raw.iloc[-1]                              # 最后一天的系数是 1
    pd.testing.assert_series_equal(adj, total)                       # 这只没有分红：两种复权一样


def test_volume_is_adjusted_the_other_way(portal):
    raw = portal.prices([K.SPLIT_4_FOR_1], fields=("close", "volume"), adjust="raw").droplevel("sid")
    adj = portal.prices([K.SPLIT_4_FOR_1], fields=("close", "volume"), adjust="split").droplevel("sid")
    before = raw.index < ts(K.SPLIT_DATE)
    assert np.allclose(adj.loc[before, "volume"], raw.loc[before, "volume"] * 4)
    assert np.allclose(adj["close"] * adj["volume"], raw["close"] * raw["volume"])     # 成交额不受拆股影响


def test_reverse_split(portal):
    raw = portal.prices([K.REVERSE_SPLIT], adjust="raw")["close"].droplevel("sid")
    adj = portal.prices([K.REVERSE_SPLIT], adjust="split")["close"].droplevel("sid")
    before = raw.index < ts(K.REVERSE_SPLIT_DATE)
    assert np.allclose(adj[before], raw[before] * 10) and np.allclose(adj[~before], raw[~before])


def test_adjustment_uses_only_corporate_actions_known_at_the_time(store, portal):
    """把时钟拨到拆股之前：那时的价格就是原始价，不受后来才发生的拆股影响。"""
    early = DataPortal(store, date(2022, 5, 2))
    raw = early.prices([K.SPLIT_4_FOR_1], adjust="raw")["close"]
    pd.testing.assert_series_equal(early.prices([K.SPLIT_4_FOR_1], adjust="split")["close"], raw)
    pd.testing.assert_series_equal(early.prices([K.SPLIT_4_FOR_1], adjust="total")["close"], raw)
    late = portal.prices([K.SPLIT_4_FOR_1], last=date(2022, 4, 29), adjust="split")["close"]
    assert np.allclose(late, raw / 4)                                # 现在看同一段：除以 4


def test_dividend_adjustment_gives_total_return(portal, store):
    d = store.read("dividends", where="sid = ? order by ex_date", params=[K.DIVIDEND_PAYER]).iloc[5]
    raw = portal.prices([K.DIVIDEND_PAYER], adjust="raw")["close"].droplevel("sid")
    total = portal.prices([K.DIVIDEND_PAYER], adjust="total")["close"].droplevel("sid")
    split = portal.prices([K.DIVIDEND_PAYER], adjust="split")["close"].droplevel("sid")
    i = raw.index.get_loc(d["ex_date"])
    prev = raw.iloc[i - 1]
    assert total.iloc[i] / total.iloc[i - 1] == pytest.approx(raw.iloc[i] / (prev - d["amount"]))   # 除息日：总收益
    assert total.iloc[i + 1] / total.iloc[i] == pytest.approx(raw.iloc[i + 1] / raw.iloc[i])        # 别的日子：一样
    pd.testing.assert_series_equal(split, raw)                       # 只调拆股：分红不动价格
    assert total.iloc[0] < raw.iloc[0] and total.iloc[-1] == raw.iloc[-1]


def test_dividend_adjustment_follows_the_clock(store):
    d = store.read("dividends", where="sid = ? order by ex_date", params=[K.SPY])
    cut = d["ex_date"].iloc[10]
    p = DataPortal(store, cut.date())                                # 除息日的开盘前：这次分红还不可见
    total = p.prices([K.SPY], adjust="total")["close"].droplevel("sid")
    raw = p.prices([K.SPY], adjust="raw")["close"].droplevel("sid")
    assert total.iloc[-1] == raw.iloc[-1]
    earlier = d["ex_date"].iloc[9]
    i = raw.index.get_loc(earlier)
    assert total.iloc[i - 1] < raw.iloc[i - 1] and total.iloc[i] == pytest.approx(raw.iloc[i])


def test_price_matrix(portal):
    m = portal.price_matrix("close", first=date(2024, 12, 2))
    assert m.index[0] == ts("2024-12-02") and m.index[-1] == ts("2024-12-31") and m.index.is_monotonic_increasing
    assert K.SPY in m.columns and K.DELISTED not in m.columns
    assert m[K.SPY].notna().all()


def test_market_cap(store):
    p = DataPortal(store, date(2024, 7, 9))
    cap = p.market_cap([K.SPY, K.DELISTED, K.SPLIT_4_FOR_1])
    assert list(cap.columns) == ["market_cap", "shares", "date"]
    assert cap.at[K.SPY, "date"] == ts("2024-07-08") and K.DELISTED not in cap.index      # 退市一年了：没有市值
    assert DataPortal(store, date(2023, 7, 6)).market_cap([K.DELISTED]).at[K.DELISTED, "date"] == ts(K.DELIST_DATE)
    old = p.market_cap([K.SPY], on=date(2022, 1, 3))
    assert old.at[K.SPY, "date"] == ts("2022-01-03")
    assert len(p.market_cap()) > 70


# —— 财报 ——

def test_statements_latest_periods(portal):
    q = portal.statements([K.SPLIT_4_FOR_1], last=8, columns=["revenue", "net_income"])
    assert q["q"].tolist() == list(range(8)) and q["period_end"].is_monotonic_decreasing
    assert list(q.columns) == ["sid", "period_end", "version", "fiscal_year", "fiscal_period", "known_date",
                               "accepted_at", "known_imputed", "revenue", "net_income", "q"]
    assert q["period_end"].iloc[0] == ts("2024-09-30")
    assert portal.statements([K.NO_STATEMENTS]).empty
    a = portal.statements([K.SPLIT_4_FOR_1], freq="A", last=2)
    assert a["fiscal_period"].tolist() == ["FY", "FY"] and a["period_end"].iloc[0] == ts("2023-12-31")


def test_restatement_shows_up_only_when_known(store):
    def net_income(as_of):
        q = DataPortal(store, as_of).statements([K.RESTATED], last=40, columns=["net_income"])
        row = q[q["period_end"] == ts(K.RESTATED_PERIOD)].iloc[0]
        return row["version"], row["net_income"]

    v1, first = net_income(K.RESTATED_KNOWN)                         # 重述那天的开盘前：还是第一版
    v2, second = net_income(date(2022, 3, 16))
    assert (v1, v2) == (1, 2) and second == pytest.approx(first * 0.8)


def test_late_filing_is_invisible_until_filed(store):
    def latest(as_of):
        return DataPortal(store, as_of).statements([K.LATE_FILER], last=1)["period_end"].iloc[0]

    assert latest(date(2023, 4, 3)) == ts("2022-09-30")              # 4 月第一个交易日：四季度的还没公布，用的是三季度的
    assert latest(K.LATE_KNOWN) == ts("2022-09-30")                  # 可知那天的开盘前也还看不到
    assert latest(datetime(2023, 4, 6, 16, 0)) == ts(K.LATE_PERIOD)  # 收盘后看得到


def test_other_event_tables(store):
    p = DataPortal(store, date(2022, 6, 1))
    e = p.earnings([K.SPLIT_4_FOR_1])
    assert (e["known_date"] <= ts("2022-05-31")).all() and e["announce_date"].is_monotonic_increasing and len(e) > 5
    assert len(p.earnings([K.SPLIT_4_FOR_1], first=date(2022, 1, 1))) == 2
    est = p.estimates([K.SPLIT_4_FOR_1])
    assert est["period_end"].is_unique and (est["date"] <= ts("2022-05-31")).all()
    assert p.sectors([K.SPLIT_4_FOR_1]).at[K.SPLIT_4_FOR_1, "sector"] is not None
    assert (p.ratings()["date"] <= ts("2022-05-31")).all()


# —— 因子表 ——

def test_features_of_a_day(store):
    p = DataPortal(store, date(2024, 12, 2))                         # 12 月第一个交易日的开盘前
    f = p.features(on=date(2024, 12, 2), grid="M")
    assert f.index.name == "sid" and f["in_universe"].all() and len(f) > 60
    assert (f["known_date"] == ts("2024-11-29")).all()
    everyone = p.features(on=date(2024, 12, 2), grid="M", only_universe=False)
    assert len(everyone) > len(f) and K.PENNY in everyone.index and K.PENNY not in f.index
    assert p.features(on=None, grid="M")["date"].iloc[0] == ts("2024-12-02")           # 可见的最新一个评级日
    assert DataPortal(store, date(2024, 11, 29)).features(on=date(2024, 12, 2), grid="M").empty    # 还不可见
    assert p.features(on=date(2024, 12, 3), grid="M").empty         # 那天不在月度网格里：空表


def test_features_names(portal):
    f = portal.features(["roic"], on=date(2024, 12, 2), grid="M")
    assert list(f.columns) == ["date", "grid", "symbol", "company_id", "price", "market_cap", "adv_60d",
                               "universe_rank", "in_universe", "stmt_age_days", "known_date", "roic"]
    with pytest.raises(KeyError, match="not in the features table"):
        portal.features(["不存在的因子"], on=date(2024, 12, 2), grid="M")


def test_features_for_tomorrow(store):
    """数据到 2024-12-31。给下一个交易日（2025-01-02）评级：把时钟拨到那天的 09:00，读得到那天的因子。"""
    p = DataPortal(store, datetime(2025, 1, 2, 9, 0))
    assert p.visible_through == date(2024, 12, 31)
    f = p.features(on=date(2025, 1, 2), grid="D")
    assert len(f) > 60 and (f["known_date"] == ts("2024-12-31")).all()


# —— 人工复核 ——

class Reviews:
    def __init__(self, rows):
        self.rows = pd.DataFrame(rows, columns=["kind", "sid", "date", "verdict"])

    def verdicts(self, kind):
        return self.rows[self.rows["kind"] == kind][["sid", "date", "verdict"]]


def test_reviews_blank_wrong_prices_and_caps(store):
    reviews = Reviews([("price", K.SPY, date(2024, 7, 2), "wrong"), ("price", K.SPY, date(2024, 7, 3), "real"),
                       ("cap", K.SPY, date(2024, 7, 8), "wrong")])
    p = DataPortal(store, date(2024, 7, 9), reviews=reviews)
    px = p.prices([K.SPY], first=date(2024, 7, 1), last=date(2024, 7, 5), adjust="raw")["close"].droplevel("sid")
    assert pd.isna(px[ts("2024-07-02")]) and px.drop(ts("2024-07-02")).notna().all()
    assert p.market_cap([K.SPY]).at[K.SPY, "date"] == ts("2024-07-05")       # 判错的那天被跳过，取前一天的
    assert DataPortal(store, date(2024, 7, 9)).market_cap([K.SPY]).at[K.SPY, "date"] == ts("2024-07-08")
    assert p.at(date(2024, 7, 9)).reviews is reviews                        # at() 带着同一份判决


# —— 截断测试 ——

def test_truncated_store_gives_the_same_answers(store, tmp_path):
    """把数据截到某一天（只留那天收盘时已经可知的行），在那一天问同样的问题，答案必须和用完整数据时一样。
    只要有任何一处用到了那天之后的数据（未来的拆股、分红、重述、改名），这个测试就会失败。"""
    from quantlab.data.store import Store
    cut = date(2022, 3, 31)                                   # 之后还有：一次拆股、多次分红、一次晚报、退市、上市
    small = Store.init(tmp_path / "cut")
    txn = small.begin("截断")
    for name, spec in TABLES.items():
        gate = "known_date" if "known_date" in spec.columns else "date"
        txn.write(name, store.read(name, where=f"{gate} <= ?", params=[cut]))
    txn.commit()
    when = datetime(cut.year, cut.month, cut.day, 16, 0)
    full, part = DataPortal(store, when), DataPortal(Store(small.root))
    assert full.visible_through == part.visible_through == cut

    sids = [K.SPY, K.SPLIT_4_FOR_1, K.REVERSE_SPLIT, K.DIVIDEND_PAYER, K.RESTATED, K.RENAMED, K.DELISTED]
    for adjust in ("raw", "split", "total"):
        a = full.prices(sids, fields=("open", "close", "volume"), adjust=adjust)
        b = part.prices(sids, fields=("open", "close", "volume"), adjust=adjust)
        pd.testing.assert_frame_equal(a, b, rtol=1e-12)
    pd.testing.assert_frame_equal(full.price_matrix("close"), part.price_matrix("close"), rtol=1e-12)
    pd.testing.assert_frame_equal(full.statements(last=12), part.statements(last=12))
    pd.testing.assert_frame_equal(full.statements(freq="A", last=3), part.statements(freq="A", last=3))
    pd.testing.assert_frame_equal(full.market_cap(), part.market_cap())
    pd.testing.assert_frame_equal(full.securities(), part.securities())
    pd.testing.assert_frame_equal(full.earnings(), part.earnings())
    pd.testing.assert_frame_equal(full.estimates(), part.estimates())
    pd.testing.assert_frame_equal(full.sectors(), part.sectors())
    pd.testing.assert_frame_equal(full.table("fx_daily", order="currency, date"), part.table("fx_daily", order="currency, date"))
    pd.testing.assert_frame_equal(full.features(grid="M", only_universe=False), part.features(grid="M", only_universe=False))
    assert full.sessions() == part.sessions()
