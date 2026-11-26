"""端到端：假的 FMP -> 装载 / 每日更新 -> 数据仓库。和造出假 FMP 的那份"世界"逐项对比。"""
from datetime import date, datetime

import pandas as pd
import pytest
from fake_fmp import FakeFmp

from quantlab.contracts.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.core import NY
from quantlab.data import update as update_mod
from quantlab.data.fmp import FmpError
from quantlab.data.load import last_settled_session, load
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.data.update import update, updated_through
from quantlab.testing import cases as K

FIRST = date(2021, 1, 4)


def ts(d):
    return pd.Timestamp(d)


def evening(d):
    return datetime(d.year, d.month, d.day, 18, 30, tzinfo=NY)


def loaded(world, tmp_path, settings, last, first=FIRST, **kw):
    fake = FakeFmp(world, last)
    version = load(tmp_path / "data", settings, first, last, fmp=fake.client(), log=lambda m: None, **kw)
    return Store(tmp_path / "data", version), fake


def sid_of(store, symbol):
    """装出来的 sid 和世界里的不一样（按代码顺序重新发的），所以用代码找。"""
    y = store.read("symbols", where="symbol_fmp = ?", params=[symbol])
    return int(y["sid"].iloc[0])


def world_symbol(world, sid):
    y = world.read("symbols", where="sid = ? order by start_date desc", params=[sid])
    return y["symbol_fmp"].iloc[0]


# —— 装载 ——

@pytest.fixture(scope="module")
def after_load(store, tmp_path_factory):
    """世界在 2022-12-30 的样子，装 2021-01-04 以来的历史。整个模块共用，只读。"""
    from quantlab.core.settings import Settings
    tmp = tmp_path_factory.mktemp("loaded")
    return loaded(store, tmp, Settings(data_root=tmp / "data"), date(2022, 12, 30))


def test_load_securities(after_load, store):
    got, _ = after_load
    sec = got.read("securities").set_index("sid")
    sym = got.read("symbols").set_index("sid")
    assert [sym.at[i, "symbol_fmp"] for i in (1, 2, 3, 4)] == ["SPY", "RSP", "IWM", "QQQ"]     # 基准 ETF 的 sid 固定
    assert (sec.loc[[1, 2, 3, 4], "security_type"] == "etf").all()
    assert len(sec) == 83                                    # 84 只里，IPO 那只 2023 年才上市
    b, a = sid_of(got, "XYZ-B"), sid_of(got, "XYZ-A")
    assert sym.at[b, "symbol_pub"] == "XYZ.B" and sec.at[b, "share_class"] == "B"
    assert sec.at[a, "company_id"] == sec.at[b, "company_id"]
    adr = sid_of(got, world_symbol(store, K.ADR))
    assert sec.at[adr, "is_adr"] and got.read("prices_daily", where="sid = ?", params=[adr]).empty    # ADR 只登记
    penny = sid_of(got, world_symbol(store, K.PENNY))
    assert sec.at[penny, "cik"] is None and sec.at[penny, "company_id"] == f"S{penny}"
    assert sym.at[sid_of(got, "NEWN"), "symbol_fmp"] == "NEWN"     # 2022 年底世界里只有新代码


def test_load_prices_match_the_world(after_load, store):
    got, _ = after_load
    for world_sid in (K.SPY, K.SPLIT_4_FOR_1, K.REVERSE_SPLIT, K.DIVIDEND_PAYER, K.PENNY):
        sid = sid_of(got, world_symbol(store, world_sid))
        cols = ["date", "open", "high", "low", "close", "volume"]
        a = got.read("prices_daily", cols, "sid = ? order by date", [sid])
        b = store.read("prices_daily", cols, "sid = ? and date >= ? and date <= ? order by date",
                       [world_sid, FIRST, date(2022, 12, 30)])
        pd.testing.assert_frame_equal(a, b)
    assert (got.read("prices_daily")["known_date"] == got.read("prices_daily")["date"]).all()


def test_load_actions_caps_calendar(after_load, store):
    got, _ = after_load
    s = sid_of(got, world_symbol(store, K.SPLIT_4_FOR_1))
    sp = got.read("splits", where="sid = ?", params=[s])
    assert sp["ratio"].tolist() == [4.0] and sp["date"].iloc[0] == ts(K.SPLIT_DATE)
    r = sid_of(got, world_symbol(store, K.REVERSE_SPLIT))
    assert got.read("splits", where="sid = ?", params=[r])["ratio"].tolist() == [0.1]
    d = sid_of(got, world_symbol(store, K.DIVIDEND_PAYER))
    a = got.read("dividends", ["ex_date", "amount"], "sid = ? order by ex_date", [d])
    b = store.read("dividends", ["ex_date", "amount"], "sid = ? and ex_date >= ? and ex_date <= ? order by ex_date",
                   [K.DIVIDEND_PAYER, FIRST, date(2022, 12, 30)])
    pd.testing.assert_frame_equal(a, b)                      # 用的是 dividend（原始金额），不是 adjDividend

    a = got.read("market_cap", ["date", "market_cap", "shares"], "sid = ? order by date", [s])
    b = store.read("market_cap", ["date", "market_cap", "shares"], "sid = ? and date >= ? and date <= ? order by date",
                   [K.SPLIT_4_FOR_1, FIRST, date(2022, 12, 30)])
    pd.testing.assert_frame_equal(a, b, rtol=1e-9)           # 股本 = 市值 ÷ 收盘价，跨拆股也对

    days = got.read("calendar", where="true order by date")
    want = store.read("calendar", where="date >= ? and date <= ? order by date", params=[FIRST, date(2022, 12, 30)])
    pd.testing.assert_frame_equal(days, want)
    assert updated_through(got) == date(2022, 12, 30)


def test_load_statements(after_load, store):
    got, _ = after_load
    sid = sid_of(got, world_symbol(store, K.SPLIT_4_FOR_1))
    cols = ["period_end", "version", "fiscal_year", "fiscal_period", "known_date", "known_imputed", "revenue",
            "net_income", "total_debt", "total_equity", "cfo"]
    a = got.read("statements", cols, "sid = ? order by period_end", [sid])
    b = store.read("statements", cols, "sid = ? and freq = 'Q' and known_date <= ? order by period_end",
                   [K.SPLIT_4_FOR_1, date(2022, 12, 30)]).tail(len(a)).reset_index(drop=True)
    assert len(a) == 20                                      # 装 2 年历史，取最近 20 个季度
    pd.testing.assert_frame_equal(a, b, check_dtype=False)   # 可知日期和世界里的完全一样（同一条接收时间的规则）

    p = sid_of(got, world_symbol(store, K.PLACEHOLDER))
    row = got.read("statements", where="sid = ? and period_end = ?", params=[p, K.PLACEHOLDER_PERIOD]).iloc[0]
    want = store.read("statements", where="sid = ? and period_end = ? and freq = 'Q'",
                      params=[K.PLACEHOLDER, K.PLACEHOLDER_PERIOD]).iloc[0]
    assert row["known_imputed"] and row["known_date"] == want["known_date"]      # 占位的接收时间：按期末 + 45 天推算

    r = sid_of(got, world_symbol(store, K.RESTATED))
    v = got.read("statements", where="sid = ? and period_end = ?", params=[r, K.RESTATED_PERIOD])
    world_v = store.read("statements", where="sid = ? and period_end = ? and freq = 'Q' order by version",
                         params=[K.RESTATED, K.RESTATED_PERIOD])
    assert v["version"].tolist() == [1]                      # 装载历史看不到重述：只有一个版本，
    assert v["net_income"].iloc[0] == pytest.approx(world_v["net_income"].iloc[1])     # 数字是重述后的，
    assert v["known_date"].iloc[0] == world_v["known_date"].iloc[0]                    # 可知日期是最初的

    no = sid_of(got, world_symbol(store, K.NO_STATEMENTS))
    assert got.read("statements", where="sid = ?", params=[no]).empty
    assert got.read("statements", where="sid <= 4").empty   # 基准 ETF 不取财报
    assert (got.read("statements")["known_date"] <= ts("2022-12-30")).all()


def test_loaded_store_works_through_the_portal(after_load, store):
    """装出来的数据能按时点读：把时钟拨回装载范围里的某一天，证券、价格、财报都在。"""
    got, _ = after_load
    p = DataPortal(got, date(2021, 6, 1))
    assert len(p.securities()) == 83                         # 证券从有价格的第一天起就存在，而不是从装载那天起
    sid = sid_of(got, world_symbol(store, K.SPLIT_4_FOR_1))
    assert len(p.prices([sid], bars=20)) == 20
    assert p.statements([sid], last=4)["q"].tolist() == [0, 1, 2, 3]
    assert p.market_cap([sid]).at[sid, "date"] == ts("2021-05-28")
    total = DataPortal(got).prices([sid], adjust="total")["close"].droplevel("sid")
    world = DataPortal(store, datetime(2022, 12, 30, 16, 0)).prices([K.SPLIT_4_FOR_1], first=FIRST, adjust="total")
    pd.testing.assert_series_equal(total, world["close"].droplevel("sid"), rtol=1e-12)     # 复权后也一样


def test_load_resumes_after_an_interruption(store, tmp_path, settings):
    last = date(2021, 3, 31)
    fake = FakeFmp(store, last)
    fake.fail_after = 400
    with pytest.raises(FmpError):
        load(tmp_path / "data", settings, FIRST, last, fmp=fake.client(), batch=20, log=lambda m: None)
    partly = Store(tmp_path / "data")
    import json
    assert 0 < partly.read("prices_daily")["sid"].nunique() < 82          # 装了几批，没装完；已提交的都在
    done = len(json.loads((tmp_path / "data" / "raw" / "_load.json").read_text())["done"])
    assert 0 < done < 82 and done % 20 == 0                  # 记成"装完"的只有完整取到的那几批（20 只一批）
    again = FakeFmp(store, last)
    version = load(tmp_path / "data", settings, FIRST, last, fmp=again.client(), batch=20, log=lambda m: None)
    full = Store(tmp_path / "data", version)
    assert full.read("prices_daily")["sid"].nunique() == 82  # 83 只里只有 ADR 不取价格
    price_calls = [q["symbol"] for e, q in again.calls if e == "historical-price-eod/non-split-adjusted"]
    assert len(price_calls) == 82 - done                     # 装完的不重装；取到一半的那批重新装
    assert updated_through(full) == last


def test_load_only_some_symbols(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2021, 3, 31), only=["C021", "XYZ-B"])
    assert sorted(got.read("symbols")["symbol_fmp"]) == ["C021", "IWM", "QQQ", "RSP", "SPY", "XYZ-B"]
    assert not [1 for e, _ in fake.calls if e == "company-screener"]      # 指定了代码就不取全市场的名单


def test_last_settled_session():
    assert last_settled_session(datetime(2026, 11, 18, 12, 0, tzinfo=NY)) == date(2026, 11, 17)     # 盘中：昨天
    assert last_settled_session(datetime(2026, 11, 18, 16, 10, tzinfo=NY)) == date(2026, 11, 17)    # 刚收盘：还不取
    assert last_settled_session(datetime(2026, 11, 18, 16, 30, tzinfo=NY)) == date(2026, 11, 18)
    assert last_settled_session(datetime(2026, 11, 21, 10, 0, tzinfo=NY)) == date(2026, 11, 20)     # 周六：周五


# —— 每日更新 ——

def test_update_one_day(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 3)
    fake.today = day
    fake.calls.clear()
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    assert report.day == day and report.version != got.version and report.fmp_calls == len(fake.calls)
    assert all(c.ok for c in report.checks), [c for c in report.checks if not c.ok]
    new = Store(got.root)
    assert new.version == report.version and updated_through(new) == day
    for world_sid in (K.SPY, K.SPLIT_4_FOR_1):
        sid = sid_of(new, world_symbol(store, world_sid))
        a = new.read("prices_daily", ["close", "volume"], "sid = ? and date = ?", [sid, day])
        b = store.read("prices_daily", ["close", "volume"], "sid = ? and date = ?", [world_sid, day])
        pd.testing.assert_frame_equal(a, b)
        a = new.read("market_cap", ["market_cap", "shares"], "sid = ? and date = ?", [sid, day])
        b = store.read("market_cap", ["market_cap", "shares"], "sid = ? and date = ?", [world_sid, day])
        pd.testing.assert_frame_equal(a, b, rtol=1e-9)
    assert new.manifest["raw"] and all((new.root / f).exists() for f in new.manifest["raw"])      # 原始响应留了档
    assert got.read("calendar")["date"].max() == ts("2022-12-30")                                 # 旧对象还是旧版本

    again = update(new, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)   # 幂等
    assert again.version == new.version and again.rows == {} and Store(got.root).version == new.version


def test_update_fills_several_missed_days(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 9)                                   # 中间漏了 4 个交易日
    fake.today = day
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    days = [d.date() for d in new.read("calendar", where="date > ? order by date", params=[date(2022, 12, 30)])["date"]]
    assert days == [date(2023, 1, 3), date(2023, 1, 4), date(2023, 1, 5), date(2023, 1, 6), date(2023, 1, 9)]
    sid = sid_of(new, "SPY")
    assert len(new.read("market_cap", where="sid = ? and date > ?", params=[sid, date(2022, 12, 30)])) == 5
    caps = new.read("market_cap", ["date", "market_cap"], "sid = ? and date > ? order by date", [sid, date(2022, 12, 30)])
    want = store.read("market_cap", ["date", "market_cap"], "sid = ? and date > ? and date <= ? order by date",
                      [K.SPY, date(2022, 12, 30), day])
    pd.testing.assert_frame_equal(caps, want, rtol=1e-9)     # 漏掉的那几天：股本沿用，市值 = 股本 × 收盘价


def test_update_refuses_before_the_close_has_settled(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 3)
    fake.today = day
    fake.calls.clear()
    with pytest.raises(DataNotReady, match="16:30"):
        update(got, day, settings, fmp=fake.client(), now=datetime(2023, 1, 3, 16, 10, tzinfo=NY), log=lambda m: None)
    assert fake.calls == [] and Store(got.root).version == got.version         # 一次接口都没调


def test_update_waits_when_fmp_has_no_data_for_the_day(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 3)                                   # 假 FMP 还停在 12-30：没有 1-3 的数据
    with pytest.raises(DataNotReady, match="SPY missing"):
        update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    assert Store(got.root).version == got.version


def test_update_blocks_when_too_many_symbols_fail(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    day = date(2023, 1, 3)
    fake.today = day
    fake.fail_symbols = {"C030", "C031", "C032", "C033"}     # 82 只里 4 只取不到：超过 2%
    with pytest.raises(DataCheckFailed, match="4 of .* could not be fetched") as e:
        update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    assert [c.name for c in e.value.checks if not c.ok] == ["prices.fetch_failures"]
    assert Store(got.root).version == got.version            # 没有提交


def test_update_needs_a_loaded_store_and_a_session(tmp_path, settings):
    empty = Store.init(tmp_path / "data")
    with pytest.raises(QuantLabError, match="first load"):
        update(empty, date(2023, 1, 3), settings, fmp=object())


def test_update_rejects_a_holiday(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    with pytest.raises(QuantLabError, match="not a trading day"):
        update(got, date(2023, 1, 2), settings, fmp=fake.client(), now=evening(date(2023, 1, 2)))


def test_update_follows_a_rename(store, tmp_path, settings):
    """2021-06-01 起 OLDN 改叫 NEWN：同一个 sid，价格接着走，旧代码那一行结束在前一个交易日。"""
    got, fake = loaded(store, tmp_path, settings, date(2021, 5, 28))
    sid = sid_of(got, K.OLD_SYMBOL)
    day = date(2021, 6, 1)
    fake.today = day
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    y = new.read("symbols", where="sid = ? order by start_date", params=[sid])
    assert y["symbol_fmp"].tolist() == [K.OLD_SYMBOL, "NEWN"]
    assert y["end_date"].iloc[0] == ts("2021-05-28") and pd.isna(y["end_date"].iloc[1])
    assert y["start_date"].iloc[1] == ts(day) and y["known_date"].iloc[1] == ts(day)
    assert len(new.read("securities")) == len(got.read("securities"))          # 没有多出一只证券
    assert len(new.read("prices_daily", where="sid = ? and date = ?", params=[sid, day])) == 1
    p = DataPortal(new)
    assert p.symbols([sid]).iloc[0] == "NEWN" and DataPortal(new, date(2021, 5, 28)).symbols([sid]).iloc[0] == K.OLD_SYMBOL


def test_update_picks_up_a_new_listing(store, tmp_path, settings):
    """2023-09-01 上市的那只：发新的 sid，从上市那天起有价格、市值和财报，并记一个"新证券"的问题。"""
    got, fake = loaded(store, tmp_path, settings, date(2023, 8, 31), first=date(2022, 1, 3))
    day = date(2023, 9, 1)
    fake.today = day
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    symbol = world_symbol(store, K.IPO)
    sid = sid_of(new, symbol)
    assert sid == int(got.read("securities")["sid"].max()) + 1
    sec = new.read("securities").set_index("sid")
    assert sec.at[sid, "first_date"] == ts(day) and sec.at[sid, "known_date"] == ts(day)
    assert len(new.read("prices_daily", where="sid = ?", params=[sid])) == 1
    assert len(new.read("market_cap", where="sid = ?", params=[sid])) == 1
    assert len(new.read("statements", where="sid = ?", params=[sid])) >= 3     # 上市前的几期财报一起取了
    assert [(i["kind"], i["sid"], i["detail"]["symbol"]) for i in report.issues] == [("new_security", sid, symbol)]


def test_update_survives_a_delisting(store, tmp_path, settings):
    """2023-06-30 之后那只退市的没有价格了：更新照常，覆盖率检查不受一只证券影响。"""
    got, fake = loaded(store, tmp_path, settings, date(2023, 6, 30), first=date(2022, 1, 3))
    day = date(2023, 7, 3)
    fake.today = day
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    sid = sid_of(new, world_symbol(store, K.DELISTED))
    assert new.read("prices_daily", where="sid = ? and date = ?", params=[sid, day]).empty
    assert next(c for c in report.checks if c.name == "prices.coverage").ok


def test_update_records_a_restatement_as_a_new_version(store, tmp_path, settings, monkeypatch):
    """世界里那家公司 2021 年二季度的财报在 2022-03-15 重述。那天的更新发现数字变了：追加版本 2，可知日期是发现那天。"""
    monkeypatch.setattr(update_mod, "RECHECK_GROUPS", 1)     # 每天复查全部证券（平时是每天 1/60）
    got, fake = loaded(store, tmp_path, settings, date(2022, 3, 14))
    sid = sid_of(got, world_symbol(store, K.RESTATED))
    before = got.read("statements", where="sid = ? and period_end = ?", params=[sid, K.RESTATED_PERIOD])
    assert before["version"].tolist() == [1]
    day = date(2022, 3, 15)
    fake.today = day
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    v = new.read("statements", where="sid = ? and period_end = ? order by version", params=[sid, K.RESTATED_PERIOD])
    assert v["version"].tolist() == [1, 2]
    assert v["net_income"].iloc[1] == pytest.approx(v["net_income"].iloc[0] * 0.8)
    assert v["known_date"].iloc[1] == ts(day) and v["known_date"].iloc[0] == before["known_date"].iloc[0]
    quarterly = lambda s: len(s.read("statements", where="freq = 'Q'"))          # noqa: E731
    assert quarterly(new) == quarterly(got) + 1              # 别的公司、别的报告期都没变，一行都不多写（年报是第一次取）
    p = DataPortal(new, day)                                 # 当天开盘前还看到第一版，收盘后看到第二版
    assert p.statements([sid], last=8, columns=["net_income"]).query("period_end == @v.period_end[0]")["version"].iloc[0] == 1
    late = DataPortal(new, evening(day))
    assert late.statements([sid], last=8, columns=["net_income"]).query("period_end == @v.period_end[0]")["version"].iloc[0] == 2


def test_update_takes_only_a_few_new_securities_at_a_time(store, tmp_path, settings, monkeypatch):
    """数据仓库只装了几只证券，名单里却有几十只没见过的：一次更新只接纳一部分，不把更新变成一次装载。"""
    from quantlab.data.ingest import sectors, securities
    monkeypatch.setattr(securities, "MAX_NEW", 3)
    monkeypatch.setattr(sectors, "GROUPS", 10 ** 6)          # 行业的轮查这次不轮到任何证券
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), only=["C021", "C022"])
    day = date(2023, 1, 3)
    fake.today = day
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    assert len(new.read("securities")) == len(got.read("securities")) + 3
    assert [i["kind"] for i in report.issues].count("new_security") == 3
    too_many = next(i for i in report.issues if i["kind"] == "too_many_new")
    assert too_many["detail"]["taken"] == 3 and too_many["detail"]["count"] > 50
    assert len([1 for e, _ in fake.calls if e == "profile"]) == 6 + 3          # 装载时 6 个，这次只查了 3 个


def test_update_without_discovery_touches_only_known_securities(store, tmp_path, settings, monkeypatch):
    from quantlab.data.ingest import sectors
    monkeypatch.setattr(sectors, "GROUPS", 10 ** 6)          # 行业的轮查这次不轮到任何证券
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), only=["C021", "C022"])
    day = date(2023, 1, 3)
    fake.today = day
    fake.calls.clear()
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None, discover=False)
    assert len(Store(got.root, report.version).read("securities")) == 6 and report.issues == []
    assert not [1 for e, _ in fake.calls if e in ("company-screener", "profile", "symbol-change")]
    assert len([1 for e, _ in fake.calls if e == "historical-price-eod/non-split-adjusted"]) == 6
    assert not [1 for e, _ in fake.calls if e == "market-capitalization-batch"]        # 和历史接口对不上，不用
    assert len([1 for e, _ in fake.calls if e == "historical-market-capitalization"]) == 6


def test_load_resumes_even_when_the_default_range_has_moved(store, tmp_path, settings):
    """装到一半停了，隔几天再跑：默认的起点和终点都往后挪了，照样接着装，范围沿用上次的。"""
    import json
    fake = FakeFmp(store, date(2021, 3, 31))
    fake.fail_after = 400
    with pytest.raises(FmpError):
        load(tmp_path / "data", settings, FIRST, date(2021, 3, 31), fmp=fake.client(), batch=20, log=lambda m: None)
    saved = json.loads((tmp_path / "data" / "raw" / "_load.json").read_text())
    assert saved["first"] == "2021-01-04" and saved["last"] == "2021-03-31" and saved["done"]

    later = FakeFmp(store, date(2021, 4, 9))                 # 一周多以后
    messages = []
    version = load(tmp_path / "data", settings, date(2021, 1, 12), date(2021, 4, 9), fmp=later.client(), batch=20,
                   log=messages.append)
    assert any("Resuming the last load" in m and "2021-01-04 to 2021-03-31" in m for m in messages)
    got = Store(tmp_path / "data", version)
    per_sid = got.sql("select sid, min(date) as lo, max(date) as hi from prices_daily group by sid")
    assert (per_sid["lo"] == ts("2021-01-04")).all() and (per_sid["hi"] == ts("2021-03-31")).all()     # 每只都是同一段
    assert len([1 for e, _ in later.calls if e == "historical-price-eod/non-split-adjusted"]) == 82 - len(saved["done"])

    wider = FakeFmp(store, date(2021, 4, 9))                 # 起点往前扩：上次装的盖不住，从头来
    load(tmp_path / "data", settings, date(2020, 6, 1), date(2021, 4, 9), fmp=wider.client(), batch=40, log=lambda m: None)
    assert len([1 for e, _ in wider.calls if e == "historical-price-eod/non-split-adjusted"]) == 82


# —— 拆股日期对不上价格 ——

def _closes(sid, rows):
    return pd.DataFrame({"sid": sid, "date": pd.to_datetime([d for d, _ in rows]), "close": [c for _, c in rows]})


def test_settle_splits():
    """FMP 记的拆股日价格没跳：最近两个交易日里的先不写；前后几天里跳了的按那天写；更早的照写让检查拦下来。"""
    from quantlab.data.update import settle_splits
    sessions = [date(2026, 11, d) for d in (10, 11, 12, 13, 16, 17, 18, 19)]
    cols = ["sid", "date", "ratio", "known_date"]
    split = lambda sid, d, r: [sid, pd.Timestamp(d), r, pd.Timestamp(d)]       # noqa: E731
    flat = [(f"2026-11-1{d}", 0.2) for d in (0, 1, 2, 3, 6, 7, 8, 9)]
    closes = pd.concat([
        _closes(1, [("2026-11-17", 10.0), ("2026-11-18", 2.5), ("2026-11-19", 2.6)]),        # 1 拆 4，11-18 跳了
        _closes(2, flat),                                                                     # 20 合 1，到今天都没跳
        _closes(3, flat[:6] + [("2026-11-18", 4.0), ("2026-11-19", 4.1)]),                    # 20 合 1，晚一天（11-18）才跳
        _closes(4, flat),                                                                     # 早就该跳、没跳
    ])
    got = pd.DataFrame([split(1, "2026-11-18", 4.0), split(2, "2026-11-19", 0.05), split(3, "2026-11-17", 0.05),
                        split(4, "2026-11-11", 0.5), split(5, "2026-11-12", 2.0)], columns=cols)
    have = pd.DataFrame({"sid": [5], "date": pd.to_datetime(["2026-11-12"]), "ratio": [2.0]})       # 5 号库里已经有了
    out, notes = settle_splits(got, have, closes, sessions)
    assert sorted((int(r.sid), r.date.date().isoformat()) for r in out.itertuples()) == \
        [(1, "2026-11-18"), (3, "2026-11-18"), (4, "2026-11-11")]
    assert out.set_index("sid").at[3, "known_date"] == pd.Timestamp("2026-11-18")
    assert {(n["kind"], n["sid"]) for n in notes} == {("split_pending", 2), ("split_redated", 3)}
    # 第二天 FMP 还记着 11-17：库里已经有改过日子的 11-18，不再写第二条
    again, notes = settle_splits(got[got["sid"] == 3], out[["sid", "date", "ratio"]], closes, sessions)
    assert again.empty and notes == []


def test_update_fetches_fama_french_weekly_and_never_blocks(store, tmp_path, settings):
    """每周第一个交易日（或表还没有时）取一次 Fama-French；同一周的其他天不取；取不到只记问题，更新照样提交。"""
    from test_french import TEXTS, zipped
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30))
    calls = []

    def get(name):
        calls.append(name)
        return zipped(TEXTS)(name)

    def broken(name):
        raise OSError("网站打不开")

    day = date(2023, 1, 3)                                    # 1 月 2 日休市：这周的第一个交易日
    fake.today = day
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None, french_get=get)
    ff = Store(got.root).read("ff_factors")
    assert len(calls) == 4 and len(ff) == 5 and (ff["known_date"] == ts(day)).all()
    assert report.rows["ff_factors"] == 5

    day = date(2023, 1, 4)                                    # 同一周：不取
    fake.today = day
    update(Store(got.root), day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None, french_get=broken)

    day = date(2023, 1, 9)                                    # 下一周的第一个交易日，网站坏了
    fake.today = day
    for d in (date(2023, 1, 5), date(2023, 1, 6), day):
        fake.today = d
        report = update(Store(got.root), d, settings, fmp=fake.client(), now=evening(d), log=lambda m: None,
                        french_get=broken)
    assert updated_through(Store(got.root)) == day
    assert [i["kind"] for i in report.issues if i["kind"].startswith("ff_")] == ["ff_fetch_failed"]
