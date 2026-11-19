"""假数据（契约 K17）：每一种特意安排的情况都确实在数据里。以后改生成器时，这些测试防止把哪一种弄丢。

这里直接用 Store.read（不经过 DataPortal）：要检查的是磁盘上的数据本身。
"""
import json
from datetime import date

import pandas as pd
import pytest

from quantlab.contracts import grades as contract
from quantlab.contracts.schemas import TABLES
from quantlab.testing import cases as K
from quantlab.testing.fixtures import fake_payload, make_runs, make_store, seed_database


def ts(d):
    return pd.Timestamp(d)


def close(store, sid):
    return store.read("prices_daily", ["date", "close"], "sid = ? order by date", [sid]).set_index("date")["close"]


def test_every_contract_table_is_there_and_valid(store):
    for name, spec in TABLES.items():
        assert store.has(name), name
        frame = store.read(name)
        assert len(frame) > 0, name
        spec.arrow(frame)                                  # 读出来再校验一遍：符合表结构


def test_same_arguments_give_the_same_data(tmp_path, store):
    again = make_store(tmp_path / "again")
    for name in TABLES:
        a, b = store.manifest["tables"][name]["partitions"], again.manifest["tables"][name]["partitions"]
        assert {k: v["sha256"] for k, v in a.items()} == {k: v["sha256"] for k, v in b.items()}, name


def test_calendar_is_the_real_one(store):
    days = store.read("calendar", where="true order by date")
    assert days["date"].iloc[0] == ts("2019-01-02") and days["date"].iloc[-1] == ts("2024-12-31")
    assert ts("2024-07-04") not in set(days["date"])
    assert days.set_index("date").at[ts("2024-07-03"), "is_half_day"]


def test_spy_is_an_etf_with_dividends(store):
    sec = store.read("securities").set_index("sid")
    assert sec.at[K.SPY, "security_type"] == "etf"
    assert len(store.read("dividends", where="sid = ?", params=[K.SPY])) >= 20
    assert len(close(store, K.SPY)) == len(store.read("calendar"))


def test_split_4_for_1(store):
    s = store.read("splits", where="sid = ?", params=[K.SPLIT_4_FOR_1])
    assert s["ratio"].tolist() == [4.0] and s["date"].iloc[0] == ts(K.SPLIT_DATE)
    c = close(store, K.SPLIT_4_FOR_1)
    i = c.index.get_loc(ts(K.SPLIT_DATE))
    assert 0.2 < c.iloc[i] / c.iloc[i - 1] < 0.3          # 原始价在拆股日掉到四分之一左右
    cap = store.read("market_cap", where="sid = ? order by date", params=[K.SPLIT_4_FOR_1])
    assert 0.9 < cap["market_cap"].iloc[i] / cap["market_cap"].iloc[i - 1] < 1.1      # 市值是连续的
    assert 3.9 < cap["shares"].iloc[i] / cap["shares"].iloc[i - 1] < 4.1


def test_reverse_split_from_below_a_dollar(store):
    s = store.read("splits", where="sid = ?", params=[K.REVERSE_SPLIT])
    assert s["ratio"].tolist() == [0.1]
    c = close(store, K.REVERSE_SPLIT)
    assert (c[c.index < ts(K.REVERSE_SPLIT_DATE)] < 1).all() and (c[c.index >= ts(K.REVERSE_SPLIT_DATE)] > 1).all()


def test_dividend_payer_pays_every_quarter(store):
    d = store.read("dividends", where="sid = ?", params=[K.DIVIDEND_PAYER])
    assert len(d) >= 20 and (d["amount"] > 0).all()


def test_delisted_has_no_prices_after_its_last_day(store):
    c = close(store, K.DELISTED)
    assert c.index[-1] == ts(K.DELIST_DATE)
    sec = store.read("securities").set_index("sid")
    assert sec.at[K.DELISTED, "last_date"] == ts(K.DELIST_DATE)
    d = store.read("delistings")
    assert d["sid"].tolist() == [K.DELISTED] and d["kind"].tolist() == ["acquired"]


def test_renamed_has_two_symbol_rows(store):
    y = store.read("symbols", where="sid = ? order by start_date", params=[K.RENAMED])
    assert y["symbol_pub"].tolist() == [K.OLD_SYMBOL, "NEWN"]
    assert y["start_date"].iloc[1] == ts(K.RENAME_DATE) and y["end_date"].iloc[0] < ts(K.RENAME_DATE)
    assert pd.isna(y["end_date"].iloc[1])


def test_two_share_classes_of_one_company(store):
    sec = store.read("securities").set_index("sid")
    assert sec.at[K.CLASS_A, "company_id"] == sec.at[K.CLASS_B, "company_id"]
    assert (sec.at[K.CLASS_A, "share_class"], sec.at[K.CLASS_B, "share_class"]) == ("A", "B")
    y = store.read("symbols").set_index("sid")
    assert (y.at[K.CLASS_B, "symbol_pub"], y.at[K.CLASS_B, "symbol_fmp"]) == ("XYZ.B", "XYZ-B")
    volume = store.sql("select sid, median(close * volume) as dv from prices_daily where sid in (?, ?) group by sid",
                       [K.CLASS_A, K.CLASS_B]).set_index("sid")["dv"]
    assert volume[K.CLASS_B] > 3 * volume[K.CLASS_A]


def test_adr_penny_illiquid(store):
    sec = store.read("securities").set_index("sid")
    assert sec.at[K.ADR, "is_adr"] and sec["is_adr"].sum() == 1
    assert (close(store, K.PENNY) < 1).all()
    assert sec.at[K.PENNY, "cik"] is None and sec.at[K.PENNY, "company_id"] == f"S{K.PENNY}"
    dv = store.sql("select median(close * volume) as dv from prices_daily where sid = ?", [K.ILLIQUID])["dv"].iloc[0]
    cap = store.sql("select median(market_cap) as c from market_cap where sid = ?", [K.ILLIQUID])["c"].iloc[0]
    assert dv < 1e6 and cap > 1e10


def test_late_filer(store):
    row = store.read("statements", where="sid = ? and freq = 'Q' and period_end = ?",
                     params=[K.LATE_FILER, K.LATE_PERIOD]).iloc[0]
    assert row["known_date"] == ts(K.LATE_KNOWN)
    assert row["known_date"] > ts("2023-04-03")            # 2023 年 4 月第一个交易日还看不到它


def test_restated_has_two_versions(store):
    v = store.read("statements", where="sid = ? and freq = 'Q' and period_end = ? order by version",
                   params=[K.RESTATED, K.RESTATED_PERIOD])
    assert v["version"].tolist() == [1, 2]
    assert v["known_date"].iloc[1] == ts(K.RESTATED_KNOWN) and v["known_date"].iloc[0] < ts("2021-09-01")
    assert abs(v["net_income"].iloc[1] / v["net_income"].iloc[0] - 0.8) < 1e-9


def test_placeholder_acceptance(store):
    row = store.read("statements", where="sid = ? and freq = 'Q' and period_end = ?",
                     params=[K.PLACEHOLDER, K.PLACEHOLDER_PERIOD]).iloc[0]
    assert row["known_imputed"]
    assert (row["accepted_at"] - ts(K.PLACEHOLDER_PERIOD)).days == 45
    assert store.read("statements", where="known_imputed")["sid"].unique().tolist() == [K.PLACEHOLDER]


def test_negative_capital_no_statements_ipo(store):
    q = store.read("statements", ["total_debt", "total_equity"], "sid = ?", [K.NEGATIVE_CAPITAL])
    assert ((q["total_debt"] + q["total_equity"]) < 0).all()
    assert store.read("statements", where="sid = ?", params=[K.NO_STATEMENTS]).empty
    assert len(close(store, K.NO_STATEMENTS)) > 1000
    assert close(store, K.IPO).index[0] == ts(K.IPO_DATE)


def test_non_usd_statements_and_fx(store):
    st = store.read("statements", where="freq = 'Q' and version = 1")
    assert (st.loc[st["sid"] == K.FOREIGN, "currency"] == "CAD").all()
    sw = st[st["sid"] == K.CURRENCY_SWITCH].set_index("period_end")["currency"]
    assert (sw[sw.index < ts(K.SWITCH_PERIOD)] == "EUR").all() and (sw[sw.index >= ts(K.SWITCH_PERIOD)] == "USD").all()
    others = st[~st["sid"].isin([K.FOREIGN, K.CURRENCY_SWITCH])]
    assert (others["currency"] == "USD").all()
    fx = store.read("fx_daily")
    days = store.read("calendar")["date"]
    assert sorted(fx["currency"].unique()) == sorted(K.FX_CURRENCIES)
    for _cur, g in fx.groupby("currency"):                  # 每个交易日一个数，当天收盘可知
        assert list(g.sort_values("date")["date"]) == list(days)
        assert (g["known_date"] == g["date"]).all() and (g["usd_per_unit"] > 0).all()
    assert fx.loc[fx["currency"] == "CAD", "usd_per_unit"].between(0.4, 1.2).all()
    assert "USD" not in set(fx["currency"])                  # 美元固定是 1，不存


def test_placeholder_features_convert_to_usd(store):
    """占位因子表按评级日前一个交易日的汇率把财报金额换成美元：FOREIGN 的盈利收益率 = 加元 TTM 净利润 × 汇率 ÷ 市值。"""
    f = store.read("features", where="grid = 'M' and sid = ?", params=[K.FOREIGN]).set_index("date")
    day = ts("2024-06-03")
    row = f.loc[day]
    st = store.read("statements", where="sid = ? and freq = 'Q' and known_date <= ?", params=[K.FOREIGN, row["known_date"]])
    ni = st.sort_values("period_end").drop_duplicates("period_end", keep="last").tail(4)["net_income"].sum()
    rate = store.read("fx_daily", where="currency = 'CAD' and date = ?", params=[row["known_date"]])["usd_per_unit"].iloc[0]
    assert row["earnings_yield"] == pytest.approx(ni * rate / row["market_cap"], rel=1e-12)


def test_statements_known_dates_follow_the_acceptance_rule(store):
    """16:00 以前接收：当天或之后的第一个交易日。16:00 及以后：之后的第一个交易日（不含当天）。"""
    from quantlab.data import calendar as cal
    st = store.read("statements", ["accepted_at", "known_date"], "version = 1 and not known_imputed")
    assert all(cal.is_session(d.date()) for d in st["known_date"].unique())     # 早年的财报落在数据开始之前的交易日
    assert (st["known_date"] < ts("2019-01-02")).any()
    after_close = st["accepted_at"].dt.hour >= 16
    assert (st.loc[after_close, "known_date"] > st.loc[after_close, "accepted_at"].dt.normalize()).all()
    assert (st.loc[~after_close, "known_date"] >= st.loc[~after_close, "accepted_at"].dt.normalize()).all()
    assert ((st["known_date"] - st["accepted_at"].dt.normalize()).dt.days <= 5).all()


def test_placeholder_features(store):
    f = store.read("features")
    assert set(f["grid"]) == {"M", "D"}
    assert {"roic", "earnings_yield", "profit_stability"} <= set(f.columns)
    last = f[(f["grid"] == "D") & (f["date"] == f["date"].max())].set_index("sid")
    assert f["date"].max() == ts("2025-01-02")             # 数据最后一天之后的下一个交易日："给明天评级"有因子可读
    assert (last["known_date"] == ts("2024-12-31")).all()
    for absent in (K.SPY, K.ADR, K.DELISTED, K.CLASS_A):
        assert absent not in last.index
    assert last.at[K.CLASS_B, "symbol"] == "XYZ.B"
    assert not last.at[K.PENNY, "in_universe"] and pd.isna(last.at[K.PENNY, "universe_rank"])
    assert not last.at[K.ILLIQUID, "in_universe"] and last.at[K.ILLIQUID, "universe_rank"] > 0
    assert pd.isna(last.at[K.NEGATIVE_CAPITAL, "roic"]) and pd.isna(last.at[K.NO_STATEMENTS, "roic"])
    assert last["in_universe"].sum() >= 60
    early = f[(f["grid"] == "M") & (f["date"] == ts("2021-05-03"))].set_index("sid")
    assert early.at[K.RENAMED, "symbol"] == K.OLD_SYMBOL and last.at[K.RENAMED, "symbol"] == "NEWN"


def test_fake_payload_follows_the_contract(store):
    body = fake_payload(store, date(2025, 1, 2), "v4", role="primary")
    assert body["schema_version"] == 2 and body["as_of"] == "2025-01-02" and body["data_through"] == "2024-12-31"
    n = sum(body["counts"][g] for g in "SABCD")
    graded = [g for g in body["grades"] if g["grade"]]
    assert n == len(graded) and body["universe"]["size"] == len(body["grades"])
    assert [contract.GRADES[contract.grade_index(g["rank"] - 1, n, 2)] for g in graded] == [g["grade"] for g in graded]
    assert any(g["reason"] == "missing_data" for g in body["grades"] if not g["grade"])


def test_make_runs_writes_the_run_layout(fresh_store):
    ids = make_runs(fresh_store, 3)
    assert len(ids) == 3
    done, failed = fresh_store.root / "runs" / ids[0], fresh_store.root / "runs" / ids[-1]
    run = json.loads((done / "run.json").read_text())
    assert run["status"] == "completed" and run["data_version"] == fresh_store.version
    ev = json.loads((done / "evaluation.json").read_text())
    assert set(ev) == {"horizon", "grid", "summary", "monthly", "yearly"}
    assert {"main", "main_t", "s_d", "changed", "coverage", "passed", "checks"} <= set(ev["summary"])
    assert len(list((done / "grades").glob("*.json"))) == len(ev["monthly"]) > 50
    assert (done / "log.txt").read_text().count("[LOG]") == len(ev["monthly"])
    assert json.loads((failed / "run.json").read_text())["status"] == "failed"
    assert not (failed / "evaluation.json").exists()


def test_seed_database(db, fresh_store):
    out = seed_database(db, fresh_store, days=5)
    assert len(out["days"]) == 5 and out["runs"] == 12
    assert db.execute("select count(*) as n from job_runs where published_seq is not null").fetchone()["n"] == 10
    roles = {r["model_version"]: r["role"] for r in db.execute("select * from grades_role_assignments")}
    assert roles == {"v4": "primary", "v5": "shadow"}
    n = db.execute("select count(*) as n from grades_rows where as_of = %s and model_version = 'v4'",
                   (out["days"][-1],)).fetchone()["n"]
    assert n >= 60
    assert seed_database(db, fresh_store) == {"days": [], "runs": 0}       # 库里已经有模型：不重复造
