"""接入器里的纯函数：清洗规则都在这里，用手写的样本测。样本的结构照真的 FMP 返回，数字是编的。"""
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from quantlab.contracts.schemas import TABLES
from quantlab.data.ingest import current_symbols, prices, securities, statements
from quantlab.data.quality import blocking_failures, run_checks
from quantlab.data.store import Store
from quantlab.testing import cases as K


def ts(d):
    return pd.Timestamp(d)


# —— 证券 ——

@pytest.mark.parametrize("symbol, name, etf, fund, adr, expected", [
    ("AAPL", "Apple Inc.", False, False, False, ("common", False, None)),
    ("SPY", "SPDR S&P 500 ETF Trust", True, False, False, ("etf", False, None)),
    ("VFIAX", "Vanguard 500 Index Fund", False, True, False, ("fund", False, None)),
    ("BRK-B", "Berkshire Hathaway Inc.", False, False, False, ("common", False, "B")),
    ("GOOG", "Alphabet Inc. Class C Capital Stock", False, False, False, ("common", False, "C")),
    ("BAC-PB", "Bank of America Corporation", False, False, False, ("preferred", False, None)),
    ("TRTN-PA", "Triton International Limited", False, False, False, ("preferred", False, None)),
    ("XYZ", "XYZ Corp 6.5% Senior Notes due 2030", False, False, False, ("preferred", False, None)),
    ("PFBC", "Preferred Bank", False, False, False, ("common", False, None)),               # 名字里有 Preferred 的正常公司
    ("KCAC-UN", "Kensington Capital Acquisition Corp. Units", False, False, False, ("other", False, None)),
    ("MTAL-WT", "Metals Acquisition Corp Warrants", False, False, False, ("other", False, None)),
    ("LOVIU", "Live Oak Acquisition Corp. VI Units", False, False, False, ("other", False, None)),
    ("ABCDW", "ABCD Holdings Warrant", False, False, False, ("other", False, None)),
    ("ABCDR", "ABCD Holdings Rights", False, False, False, ("other", False, None)),
    ("AACQU", "Artius Acquisition Inc.", False, False, False, ("other", False, None)),      # 名字里没写 Units，按第五个字母认
    ("CHKEW", "Chesapeake Energy Corporation", False, False, False, ("other", False, None)),
    ("AEBIV", "Aebi Schmidt Holding AG Common Stock When-Issued", False, False, False, ("other", False, None)),
    ("GAINL", "Gladstone Investment Corporation", False, False, False, ("other", False, None)),   # 票据
    ("AVGOP", "Broadcom Inc.", False, False, False, ("preferred", False, None)),
    ("FITBO", "Fifth Third Bancorp", False, False, False, ("preferred", False, None)),
    ("GOOGL", "Alphabet Inc.", False, False, False, ("common", False, None)),               # 以 L 结尾的普通股，例外
    ("LBRDK", "Liberty Broadband Corporation", False, False, False, ("common", False, None)),    # K、A、B 是股票类别
    ("DISCA", "Warner Bros. Discovery, Inc.", False, False, False, ("common", False, None)),
    ("GSTCQ", "Gastar Exploration Inc.", False, False, False, ("common", False, None)),         # Q：破产中，仍是普通股
    ("UNTC", "Unit Corporation", False, False, False, ("common", False, None)),             # 公司就叫 Unit
    ("TSM", "Taiwan Semiconductor Manufacturing Company Limited", False, False, True, ("common", True, None)),
    ("ARM", "Arm Holdings plc American Depositary Shares", False, False, False, ("common", True, None)),   # profile 没标，名字里有
])
def test_classify(symbol, name, etf, fund, adr, expected):
    assert securities.classify(symbol, name, etf, fund, adr) == expected


def test_symbol_and_company_id():
    assert securities.pub_symbol("BRK-B") == "BRK.B" and securities.pub_symbol("AAPL") == "AAPL"
    assert securities.company_id("320193", 7) == "0000320193" and securities.company_id("0000320193", 7) == "0000320193"
    assert securities.company_id(None, 7) == "S7" and securities.company_id("0000000000", 7) == "S7"
    assert securities.company_id(float("nan"), 7) == "S7"
    assert securities.clean_cik("0000000000") is None and securities.clean_cik("70858") == "0000070858"


def profiles(rows):
    cols = ["symbol", "name", "exchange", "cik", "is_adr", "is_etf", "is_fund", "ipo_date"]
    return pd.DataFrame([dict(zip(cols, r, strict=True)) for r in rows], columns=cols)


def test_new_rows_are_deterministic_and_put_benchmarks_first():
    p = profiles([("ZZZ", "Z Corp", "NYSE", "0000000009", False, False, False, "2010-06-01"),
                  ("QQQ", "Invesco QQQ", "NASDAQ", None, False, True, False, "1999-03-10"),
                  ("AAA", "A Corp", "NASDAQ", None, False, False, False, None),
                  ("SPY", "SPDR", "AMEX", None, False, True, False, "1993-01-29"),
                  ("NEW", "New Corp", "NYSE", "0000000008", False, False, False, "2030-01-01")])
    sec, sym = securities.new_rows(p, 1, date(2026, 11, 18))
    assert sym["symbol_fmp"].tolist() == ["SPY", "QQQ", "AAA", "NEW", "ZZZ"] and sec["sid"].tolist() == [1, 2, 3, 4, 5]
    again, _ = securities.new_rows(p.sample(frac=1, random_state=1), 1, date(2026, 11, 18))
    pd.testing.assert_frame_equal(sec, again)
    assert sec["company_id"].tolist() == ["S1", "S2", "S3", "0000000008", "0000000009"]
    assert sec["first_date"].tolist() == [date(1993, 1, 29), date(1999, 3, 10), date(2026, 11, 18),
                                          date(2026, 11, 18), date(2010, 6, 1)]      # 没有或在未来的上市日期：用今天
    assert (sec["known_date"] == sec["first_date"]).all() and (sym["start_date"] == sec["first_date"]).all()
    TABLES["securities"].arrow(sec)
    TABLES["symbols"].arrow(sym)


def test_listing_date_moves_to_a_session():
    p = profiles([("AAA", "A", "NYSE", None, False, False, False, "2024-07-04")])      # 假日上市：顺延
    sec, _ = securities.new_rows(p, 1, date(2026, 11, 18))
    assert sec["first_date"].iloc[0] == date(2024, 7, 5)


def test_match_renames():
    current = pd.Series({"OLDN": 9, "AAA": 3, "KEEP": 5})
    changes = pd.DataFrame({"date": ["2021-06-01", "2021-06-01", "2020-01-01"], "old": ["OLDN", "KEEP", "XXX"],
                            "new": ["NEWN", "KEPT", "AAA2"]})
    listed = {"NEWN", "AAA", "KEEP", "KEPT", "AAA2"}
    got = securities.match_renames(["NEWN", "KEPT", "AAA2"], current, listed, changes)
    assert got == {"NEWN": 9}                 # KEEP 还在名单里：不是改名；XXX 不是我们的代码
    assert securities.match_renames(["NEWN"], current, listed, changes.iloc[:0]) == {}


def test_rename_rows_close_the_old_symbol():
    symbols = pd.DataFrame({"sid": [9], "start_date": pd.to_datetime(["2019-01-02"]), "end_date": [pd.NaT],
                            "symbol_fmp": ["OLDN"], "symbol_pub": ["OLDN"], "known_date": pd.to_datetime(["2019-01-02"])})
    rows = securities.rename_rows(symbols, {"NEW-N": 9}, date(2021, 6, 1), date(2021, 5, 28))
    assert rows["symbol_fmp"].tolist() == ["OLDN", "NEW-N"] and rows["symbol_pub"].tolist() == ["OLDN", "NEW.N"]
    assert rows["end_date"].iloc[0] == date(2021, 5, 28) and rows["end_date"].iloc[1] is None
    merged = securities._replace_rows(symbols, rows)
    assert len(merged) == 2 and merged["end_date"].notna().sum() == 1
    assert current_symbols(merged).to_dict() == {"NEW-N": 9}


def test_infer_renames_by_cik_and_share_class():
    sec = pd.DataFrame({"sid": [5, 6], "cik": ["0000000001", "0000000001"], "security_type": ["common", "common"],
                        "share_class": ["A", "B"]})
    current = pd.Series({"OLD-A": 5, "OLD-B": 6})
    p = profiles([("NEW-B", "New Co Class B", "NYSE", "0000000001", False, False, False, None),
                  ("OTHER", "Other", "NYSE", "0000000002", False, False, False, None)])
    assert securities.infer_renames(p, sec, current, listed={"NEW-B", "OTHER", "OLD-A"}) == {"NEW-B": 6}
    assert securities.infer_renames(p, sec, current, listed={"NEW-B", "OLD-A", "OLD-B"}) == {}     # 旧代码还在：不是改名


def test_set_first_dates_only_moves_earlier():
    sec = pd.DataFrame({"sid": [1, 2], "first_date": pd.to_datetime(["2022-12-30", "2019-01-02"]),
                        "known_date": pd.to_datetime(["2022-12-30", "2019-01-02"])})
    sym = pd.DataFrame({"sid": [1, 1, 2], "start_date": pd.to_datetime(["2022-12-30", "2023-05-01", "2019-01-02"]),
                        "known_date": pd.to_datetime(["2022-12-30", "2023-05-01", "2019-01-02"])})
    first = pd.Series({1: ts("2021-01-04"), 2: ts("2021-01-04")})
    s, y = securities.set_first_dates(sec, sym, first)
    assert s["sid"].tolist() == [1] and s["first_date"].iloc[0] == ts("2021-01-04")      # 2 的上市日期更早：不动
    assert y["start_date"].tolist() == [ts("2021-01-04"), ts("2023-05-01"), ts("2019-01-02")]     # 只动第一行代码


def test_tracked_leaves_out_adrs_and_odd_types():
    sec = pd.DataFrame({"sid": [1, 2, 3, 4, 5], "security_type": ["etf", "common", "common", "preferred", "other"],
                        "is_adr": [False, False, True, False, False]})
    assert securities.tracked(sec)["sid"].tolist() == [1, 2]


# —— 价格 ——

def test_price_rows_read_the_misleading_field_names():
    """不复权接口的字段叫 adjOpen、adjClose，内容是原始价。"""
    raw = [{"symbol": "AAA", "date": "2024-01-03", "adjOpen": 10.5, "adjHigh": 11, "adjLow": 10, "adjClose": 10.8, "volume": 1000},
           {"symbol": "AAA", "date": "2024-01-02", "adjOpen": 0, "adjHigh": None, "adjLow": 9.5, "adjClose": 10.0, "volume": -5},
           {"symbol": "AAA", "date": "2024-01-02", "adjOpen": 1, "adjHigh": 1, "adjLow": 1, "adjClose": 1.0, "volume": 1},
           {"symbol": "AAA", "date": "2024-01-04", "adjOpen": 10, "adjHigh": 10, "adjLow": 10, "adjClose": 0, "volume": 10},
           {"symbol": "AAA", "date": "2024-01-05", "adjOpen": 10, "adjHigh": 10, "adjLow": 10, "adjClose": None, "volume": 10}]
    got = prices.price_rows(7, raw)
    assert got["date"].tolist() == [ts("2024-01-02"), ts("2024-01-03")]            # 升序；重复的日期留第一条；没有收盘价的不要
    assert got.iloc[0][["open", "high", "low", "close", "volume"]].tolist() == [10.0, 10.0, 9.5, 10.0, 0.0]   # 缺的用收盘价补
    assert got.iloc[1]["close"] == 10.8 and (got["sid"] == 7).all() and (got["known_date"] == got["date"]).all()
    TABLES["prices_daily"].arrow(got)
    assert prices.price_rows(7, []).empty


def test_restated_counts_changed_closes():
    old = pd.DataFrame({"sid": [1, 1, 2], "date": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-03"]), "close": [10.0, 11.0, 5.0]})
    new = old.assign(close=[10.0, 11.5, 5.0])
    assert prices.restated(old, new) == 1 and prices.restated(old, old) == 0 and prices.restated(old.iloc[:0], new) == 0


def test_split_rows():
    raw = [{"symbol": "A", "date": "2020-08-31", "numerator": 4, "denominator": 1},
           {"symbol": "A", "date": "2021-03-01", "numerator": 1, "denominator": 10},
           {"symbol": "A", "date": "2022-01-03", "numerator": 1, "denominator": 1},        # 1:1 不算拆股
           {"symbol": "A", "date": "2022-02-01", "numerator": 3, "denominator": 0},        # 分母是 0：不要
           {"symbol": "A", "date": None, "numerator": 2, "denominator": 1}]
    got = prices.split_rows(3, raw)
    assert got["ratio"].tolist() == [4.0, 0.1] and (got["known_date"] == got["date"]).all()
    TABLES["splits"].arrow(got)


def test_dividend_rows_use_the_raw_amount_and_add_same_day_payments():
    raw = [{"symbol": "A", "date": "2020-08-07", "dividend": 0.82, "adjDividend": 0.205},
           {"symbol": "A", "date": "2020-08-07", "dividend": 0.10, "adjDividend": 0.025},
           {"symbol": "A", "date": "2020-05-08", "dividend": 0, "adjDividend": 0}]
    got = prices.dividend_rows(3, raw)
    assert got["ex_date"].tolist() == [ts("2020-08-07")] and got["amount"].iloc[0] == pytest.approx(0.92)
    TABLES["dividends"].arrow(got)


def test_cap_rows_use_fmp_when_given_and_carry_shares_otherwise():
    px = pd.DataFrame({"sid": 1, "date": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]),
                       "close": [100.0, 110.0, 30.0, 31.0]})
    caps = pd.DataFrame({"sid": [1], "date": pd.to_datetime(["2024-01-02"]), "market_cap": [1000.0]})
    splits = pd.DataFrame({"sid": [1], "date": pd.to_datetime(["2024-01-04"]), "ratio": [4.0]})
    none = pd.DataFrame(columns=["sid", "date", "shares"])
    got = prices.cap_rows(caps, px, splits, none).set_index("date")
    assert got["shares"].tolist() == [10.0, 10.0, 40.0, 40.0]                      # 拆股日起股本乘 4
    assert got["market_cap"].tolist() == [1000.0, 1100.0, 1200.0, 1240.0]          # 没给市值的日子：股本 × 收盘价
    TABLES["market_cap"].arrow(got.reset_index())


def test_cap_rows_start_from_the_last_known_shares():
    px = pd.DataFrame({"sid": [1, 1, 2], "date": pd.to_datetime(["2024-01-03", "2024-01-04", "2024-01-03"]), "close": [10.0, 4.0, 7.0]})
    known = pd.DataFrame({"sid": [1], "date": pd.to_datetime(["2024-01-02"]), "shares": [100.0]})
    splits = pd.DataFrame({"sid": [1, 1], "date": pd.to_datetime(["2023-06-01", "2024-01-04"]), "ratio": [2.0, 3.0]})
    got = prices.cap_rows(pd.DataFrame(columns=["sid", "date", "market_cap"]), px, splits, known)
    assert got["sid"].tolist() == [1, 1]                                           # 2 既没有市值也没有已知的股本：不出
    assert got["shares"].tolist() == [100.0, 300.0]                                # 已知股本之前的拆股不重复算
    assert got["market_cap"].tolist() == [1000.0, 1200.0]
    assert prices.cap_rows(known.rename(columns={"shares": "market_cap"}), px.iloc[:0], splits, known).empty


# —— 财报 ——

def stmt(period, accepted, **values):
    return {"date": period, "symbol": "AAA", "reportedCurrency": "USD", "acceptedDate": accepted, "fiscalYear": period[:4],
            "period": "Q1", **values}


def three(period, accepted, revenue=100.0, net=10.0):
    return ([stmt(period, accepted, revenue=revenue, netIncome=net, operatingIncome=20.0)],
            [stmt(period, accepted, totalAssets=500.0, totalDebt=50.0, totalStockholdersEquity=200.0)],
            [stmt(period, accepted, netCashProvidedByOperatingActivities=30.0, capitalExpenditure=-5.0)])


@pytest.mark.parametrize("accepted, known", [
    ("2024-05-02 08:05:15", "2024-05-02"),      # 盘前：当天
    ("2024-05-02 15:59:59", "2024-05-02"),      # 收盘前：当天
    ("2024-05-02 16:00:00", "2024-05-03"),      # 16:00 及以后：下一个交易日
    ("2024-05-03 18:30:00", "2024-05-06"),      # 周五盘后：周一
    ("2024-05-04 10:00:00", "2024-05-06"),      # 周六：周一
    ("2024-07-03 16:30:00", "2024-07-05"),      # 假日前一天盘后：假日后
])
def test_known_date_follows_the_acceptance_time(accepted, known):
    got = statements.transform(7, "Q", *three("2024-03-31", accepted))
    assert got["known_date"].iloc[0] == ts(known) and not got["known_imputed"].iloc[0]
    assert statements.known_session(datetime.fromisoformat(accepted)) == date.fromisoformat(known)


def test_transform_maps_fields_and_takes_the_latest_acceptance():
    i, b, c = three("2024-03-31", "2024-05-02 08:00:00")
    b[0]["acceptedDate"] = "2024-05-08 17:00:00"                                   # 资产负债表晚到：以最晚的为准
    got = statements.transform(7, "Q", i, b, c)
    row = got.iloc[0]
    assert (row["sid"], row["freq"], row["version"], row["fiscal_year"], row["fiscal_period"], row["currency"]) == \
           (7, "Q", 1, 2024, "Q1", "USD")
    assert (row["revenue"], row["net_income"], row["total_debt"], row["total_equity"], row["cfo"], row["capex"]) == \
           (100.0, 10.0, 50.0, 200.0, 30.0, -5.0)
    assert np.isnan(row["gross_profit"])                                           # FMP 没给的科目：空
    assert row["accepted_at"] == ts("2024-05-08 17:00:00") and row["known_date"] == ts("2024-05-09")
    TABLES["statements"].arrow(got)


@pytest.mark.parametrize("freq, accepted, days", [("Q", "2024-03-31 00:00:00", 45), ("A", "2024-04-05 06:00:00", 90),
                                                   ("Q", None, 45)])
def test_placeholder_acceptance_is_imputed(freq, accepted, days):
    got = statements.transform(7, freq, *three("2024-03-31", accepted))
    assert got["known_imputed"].iloc[0]
    assert got["accepted_at"].iloc[0] == ts("2024-03-31") + pd.Timedelta(days=days)
    assert got["known_date"].iloc[0] >= got["accepted_at"].iloc[0].normalize()


def test_transform_needs_all_three_statements():
    i, b, c = three("2024-03-31", "2024-05-02 08:00:00")
    assert statements.transform(7, "Q", i, b, []).empty
    c[0]["date"] = "2023-12-31"                                                    # 现金流量表是别的报告期：对不上
    assert statements.transform(7, "Q", i, b, c).empty
    two = statements.transform(7, "Q", i + three("2023-12-31", "2024-02-01 08:00:00")[0],
                               b + three("2023-12-31", "2024-02-01 08:00:00")[1],
                               c[:0] + three("2024-03-31", "2024-05-02 08:00:00")[2])
    assert two["period_end"].tolist() == [ts("2024-03-31")]


def test_merge_versions():
    old = statements.transform(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00"))
    same = statements.transform(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00"))
    assert statements.merge_versions(old, same, date(2024, 6, 3)).empty            # 没变：不写

    tiny = statements.transform(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00", net=10.0 + 1e-9))
    assert statements.merge_versions(old, tiny, date(2024, 6, 3)).empty            # 小于容差：不算变

    changed = statements.transform(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00", net=8.0))
    add = statements.merge_versions(old, changed, date(2024, 6, 3))
    assert add["version"].tolist() == [2] and add["net_income"].iloc[0] == 8.0
    assert add["known_date"].iloc[0] == ts("2024-06-03")                           # 发现变化的那天
    assert add["accepted_at"].iloc[0] == ts("2024-02-01 08:00:00")

    both = pd.concat([old, add])
    again = statements.merge_versions(both, changed, date(2024, 6, 4))
    assert again.empty                                                             # 和最新的版本比，不是和第一版比
    third = statements.merge_versions(both, same, date(2024, 6, 5))
    assert third["version"].tolist() == [3]                                        # 又改回去了：也是一次变化

    new_period = statements.transform(7, "Q", *three("2024-03-31", "2024-05-02 08:00:00"))
    add = statements.merge_versions(old, pd.concat([same, new_period]), date(2024, 6, 3))
    assert add["period_end"].tolist() == [ts("2024-03-31")] and add["version"].tolist() == [1]
    assert add["known_date"].iloc[0] == ts("2024-05-02")                           # 新的报告期：用接收时间算的日子

    filled = statements.transform(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00"))
    filled["gross_profit"] = 40.0                                                  # 原来是空的，现在有值了：算变化
    assert statements.merge_versions(old, filled, date(2024, 6, 3))["version"].tolist() == [2]
    assert len(statements.merge_versions(old.iloc[:0], same, date(2024, 6, 3))) == 1


def test_overdue():
    have = pd.DataFrame({"sid": [1, 1, 2], "freq": ["Q", "Q", "Q"],
                         "period_end": pd.to_datetime(["2024-03-31", "2024-06-30", "2024-03-31"])})
    assert statements.overdue(have, [1, 2, 3], date(2024, 9, 1)) == [2, 3]         # 2 的最新一期过去 100 多天了；3 一份都没有


# —— 检查 ——

def test_checks_pass_on_good_data(store):
    checks = run_checks(store, date(2024, 12, 31), failed=1, tracked=80)
    assert [c.name for c in checks] == ["calendar.matches_exchange", "prices.has_day", "prices.coverage",
                                        "prices.fetch_failures", "keys.unique", "known.not_null", "splits.consistent",
                                        "caps.coverage", "rows.jump", "prices.restated", "statements.fresh",
                                        "fx.coverage", "fx.jumps", "caps.suspects", "prices.suspects", "ff.fresh"]
    assert all(c.ok for c in checks) and not blocking_failures(checks)
    assert "1,510 trading days" in checks[0].detail and "83" in checks[2].detail


def test_split_check_sees_the_recent_split(store):
    checks = {c.name: c for c in run_checks(store, date(2022, 6, 3))}
    assert checks["splits.consistent"].ok and "Splits in the last 10 days: 1," in checks["splits.consistent"].detail


def broken(store, tmp_path, table, change):
    """把假数据的一张表改坏，得到一个新的 Store。"""
    import shutil
    root = tmp_path / "broken"
    shutil.copytree(store.root, root)
    s = Store(root)
    txn = s.begin("改坏")
    txn.write(table, change(s.read(table)), replace_table=True)
    return Store(root, txn.commit())


def test_checks_catch_each_kind_of_damage(store, tmp_path):
    day = date(2024, 12, 31)

    def failing(s, **kw):
        return [c.name for c in blocking_failures(run_checks(s, day, **kw))]

    assert failing(broken(store, tmp_path / "a", "calendar", lambda d: d[d["date"] != ts("2024-12-24")])) == ["calendar.matches_exchange"]
    no_spy = broken(store, tmp_path / "b", "prices_daily", lambda d: d[~((d["sid"] == K.SPY) & (d["date"] == ts(day)))])
    assert failing(no_spy) == ["prices.has_day"]
    half = broken(store, tmp_path / "c", "prices_daily", lambda d: d[~((d["sid"] > 40) & (d["date"] == ts(day)))])
    assert failing(half) == ["prices.coverage"]
    assert failing(store, failed=3, tracked=80) == ["prices.fetch_failures"]
    no_caps = broken(store, tmp_path / "d", "market_cap", lambda d: d[~((d["sid"] > 60) & (d["date"] == ts(day)))])
    assert failing(no_caps) == ["caps.coverage"]
    wrong_split = broken(store, tmp_path / "e", "splits", lambda d: d.assign(ratio=d["ratio"].replace(4.0, 1.5)))
    bad = blocking_failures(run_checks(wrong_split, date(2022, 6, 3)))
    assert [c.name for c in bad] == ["splits.consistent"] and str(K.SPLIT_4_FOR_1) in bad[0].detail
    warn = [c for c in run_checks(store, day, restated=7) if not c.ok]
    assert [(c.name, c.level) for c in warn] == [("prices.restated", "warn")] and "7 closing prices" in warn[0].detail


def test_a_reviewed_split_no_longer_blocks(store, tmp_path):
    """FMP 的拆股和价格对不上、人看过记了判决（kind = split，day = 拆股日）：splits.consistent 放行，别的种类的判决不算。"""
    from quantlab.data.quality import MemoryReviews
    wrong_split = broken(store, tmp_path, "splits", lambda d: d.assign(ratio=d["ratio"].replace(4.0, 1.5)))
    day = date(2022, 6, 3)
    when = wrong_split.read("splits", where="sid = ? and ratio = 1.5", params=[K.SPLIT_4_FOR_1])["date"].iloc[0]
    reviews = MemoryReviews()
    reviews.set("cap", K.SPLIT_4_FOR_1, when.date(), "real")
    assert [c.name for c in blocking_failures(run_checks(wrong_split, day, reviews=reviews))] == ["splits.consistent"]
    reviews.set("split", K.SPLIT_4_FOR_1, when.date(), "wrong")
    check = {c.name: c for c in run_checks(wrong_split, day, reviews=reviews)}["splits.consistent"]
    assert check.ok and "already reviewed" in check.detail


def test_a_stuck_split_lists_what_to_judge(store, tmp_path):
    """卡住的拆股逐条放进 items（后台照着列出来让人判）：sid、代码、拆股日、比例、两天的收盘、折算后的倍数。"""
    wrong_split = broken(store, tmp_path, "splits", lambda d: d.assign(ratio=d["ratio"].replace(4.0, 1.5)))
    when = wrong_split.read("splits", where="sid = ? and ratio = 1.5", params=[K.SPLIT_4_FOR_1])["date"].iloc[0]
    check = {c.name: c for c in run_checks(wrong_split, date(2022, 6, 3))}["splits.consistent"]
    [item] = check.items
    assert (item["kind"], item["sid"], item["day"], item["ratio"]) == ("split", K.SPLIT_4_FOR_1, f"{when:%Y-%m-%d}", 1.5)
    assert item["symbol"] and item["symbol"] in check.detail and "console" in check.detail
    assert item["move"] == pytest.approx(item["close"] * 1.5 / item["prev_close"]) and not 0.5 <= item["move"] <= 2
    assert not {c.name: c for c in run_checks(store, date(2022, 6, 3))}["splits.consistent"].items   # 通过的不给


def test_statements_align_by_fiscal_quarter_when_period_ends_disagree():
    """FMP 有时三张表给同一期写了不同的期末（MSTR 2026 年三季度：利润表 10-25，另两张 09-30）。按财年和季度对上，
    期末取多数的那个；三个都不一样取资产负债表的；相差太远的不算同一期。"""
    from quantlab.data.ingest.statements import transform

    def row(d, fy, p, acc, **kw):
        return {"date": d, "fiscalYear": fy, "period": p, "acceptedDate": acc, "reportedCurrency": "USD", **kw}
    inc = [row("2026-10-25", "2026", "Q3", "2026-10-29 16:05:00", revenue=10),
           row("2026-06-30", "2026", "Q2", "2026-08-03 08:00:00", revenue=9),
           row("2026-03-31", "2026", "Q1", "2026-05-06 08:00:00", revenue=8),
           row("2025-12-31", "2025", "Q4", "2026-02-19 08:00:00", revenue=7)]
    bal = [row("2026-09-30", "2026", "Q3", "2026-11-02 08:00:00", totalAssets=100),
           row("2026-06-30", "2026", "Q2", "2026-08-03 08:00:00", totalAssets=90),
           row("2026-04-02", "2026", "Q1", "2026-05-06 08:00:00", totalAssets=80),
           row("2025-09-30", "2025", "Q4", "2026-02-19 08:00:00", totalAssets=70)]           # 差 92 天：不算
    cf = [row("2026-09-30", "2026", "Q3", "2026-11-02 08:00:00", freeCashFlow=1),
          row("2026-07-26", "2026", "Q2", "2026-07-30 08:00:00", freeCashFlow=2),
          row("2026-03-29", "2026", "Q1", "2026-05-06 08:00:00", freeCashFlow=3),
          row("2025-12-31", "2025", "Q4", "2026-02-19 08:00:00", freeCashFlow=4)]
    t = transform(1, "Q", inc, bal, cf)
    assert t["period_end"].tolist() == [ts("2026-04-02"), ts("2026-06-30"), ts("2026-09-30")]
    assert t["revenue"].tolist() == [8, 9, 10] and t["fcf"].tolist() == [3, 2, 1] and t["total_assets"].tolist() == [80, 90, 100]
    assert t["known_date"].iloc[-1] == ts("2026-11-02")          # 三张表里最晚的接收时间


def test_prices_and_actions_stay_on_sessions():
    """不是交易日的价格不要；落在休市日的拆股和分红顺延到下一个交易日（known_date 一定是交易日）。"""
    rows = [{"date": "2024-11-29", "adjClose": 10.0, "volume": 5}, {"date": "2024-11-30", "adjClose": 0.1, "volume": 1},
            {"date": "2024-11-28", "adjClose": 0.2, "volume": 1}]
    assert prices.price_rows(3, rows)["date"].tolist() == [ts("2024-11-29")]
    sp = prices.split_rows(3, [{"date": "2001-09-12", "numerator": 2, "denominator": 1},
                               {"date": "1954-05-05", "numerator": 3, "denominator": 1}])     # 日历开始以前的不要
    assert sp["date"].tolist() == sp["known_date"].tolist() == [ts("2001-09-17")]
    dv = prices.dividend_rows(3, [{"date": "2024-11-28", "dividend": 0.5}, {"date": "2024-11-29", "dividend": 0.1}])
    assert dv["ex_date"].tolist() == [ts("2024-11-29")] and dv["amount"].iloc[0] == pytest.approx(0.6)
