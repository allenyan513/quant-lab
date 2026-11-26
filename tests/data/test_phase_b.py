"""五张表的"转"、每日更新里的新几步、可疑值和人工复核、回填、同步和清理、补退市公司。"""
import json
import shutil
from datetime import UTC, date, datetime, timedelta

import pandas as pd
import pytest
from fake_fmp import FakeFmp
from test_pipeline import FIRST, evening, loaded, sid_of, world_symbol

from quantlab.data import quality as Q
from quantlab.data.backfill import backfill
from quantlab.data.ingest import delistings, earnings, estimates, ratings, sectors
from quantlab.data.store import Store
from quantlab.data.sync import gc, pull
from quantlab.data.update import update
from quantlab.testing import cases as K


def ts(d):
    return pd.Timestamp(d)


# —— 转：纯函数 ——

def test_earnings_known_two_sessions_after_and_only_announced():
    rows = [{"date": "2024-05-02", "epsActual": 1.5, "epsEstimated": 1.4, "revenueActual": 100, "revenueEstimated": 99},
            {"date": "2024-08-01", "epsActual": None, "epsEstimated": 1.6},          # 还没公告
            {"date": "2024-05-03", "epsActual": 2.0}]                                 # 周五公告
    e = earnings.earning_rows(7, rows)
    assert e["announce_date"].tolist() == [ts("2024-05-02"), ts("2024-05-03")]
    assert e["known_date"].tolist() == [ts("2024-05-06"), ts("2024-05-07")]          # 第 2 个交易日（跳过周末）
    assert e["when"].isna().all() and e["period_end"].isna().all()
    assert e["revenue_actual"].iloc[0] == 100 and pd.isna(e["revenue_estimate"].iloc[1])


def test_ratings_take_the_new_york_day_and_late_news_counts_next_session():
    rows = [{"date": "2024-05-04", "gradingCompany": "甲", "previousGrade": "Hold", "newGrade": "Buy", "action": "upgrade"},
            {"publishedDate": "2024-05-06T21:30:00.000Z", "gradingCompany": "乙", "newGrade": "Sell", "action": "downgrade"},
            {"publishedDate": "2024-05-06T13:00:00.000Z", "gradingCompany": "丙", "newGrade": "Buy", "action": "initialise"},
            {"date": "2024-05-06", "gradingCompany": "", "newGrade": "Buy"}]           # 没有机构名
    r = ratings.rating_rows(3, rows).set_index("firm")
    assert list(r.index) == ["甲", "乙", "丙"]
    assert r.at["甲", "known_date"] == ts("2024-05-06")                                 # 周六的评级，周一可知
    assert r.at["乙", "date"] == ts("2024-05-06") and r.at["乙", "known_date"] == ts("2024-05-07")   # 美东 17:30
    assert r.at["丙", "known_date"] == ts("2024-05-06") and r.at["丙", "from_grade"] is None


def test_estimates_snapshot_is_dated_the_day_we_saw_it():
    rows = [{"date": "2027-06-30", "epsAvg": 2.0, "epsHigh": 2.5, "epsLow": 1.5, "revenueAvg": 10, "numAnalystsEps": 12},
            {"date": "2026-09-30", "epsAvg": 1.8, "revenueAvg": 9, "numAnalystsEps": 10},
            {"date": "2025-12-31", "epsAvg": 1.0, "revenueAvg": 8}]                     # 太早：是"最后的值"，不要
    e = estimates.estimate_rows(5, "Q", rows, date(2026, 11, 18))
    assert e["period_end"].tolist() == [ts("2026-09-30"), ts("2027-06-30")]
    assert (e["date"] == ts("2026-11-18")).all() and (e["known_date"] == ts("2026-11-18")).all()
    assert e["n_analysts"].tolist() == [10, 12] and set(estimates.due(list(range(20)), 3)) == {3, 13}


def test_sectors_first_row_at_first_date_then_only_changes():
    first = pd.Series({1: ts("2010-01-04"), 2: ts("2015-03-02")})
    p = pd.DataFrame({"sid": [1, 2], "sector": ["Tech", "Energy"], "industry": ["Software", ""]})
    rows = sectors.sector_rows(p, pd.DataFrame(columns=sectors.COLUMNS), first, date(2026, 11, 18))
    assert rows["date"].tolist() == [ts("2010-01-04"), ts("2015-03-02")] and rows["industry"].iloc[1] is None
    again = sectors.sector_rows(p.assign(sector=["Tech", "Utilities"]), rows, first, date(2026, 11, 19))
    assert again[["sid", "sector"]].values.tolist() == [[2, "Utilities"]] and again["date"].iloc[0] == ts("2026-11-19")


def test_delisting_rules():
    sessions = [date(2024, 7, d) for d in (1, 2, 3, 5, 8, 9, 10)]
    last = pd.Series({1: ts("2024-07-10"), 2: ts("2024-07-02"), 3: ts("2024-07-03")})
    assert delistings.stale(last, sessions) == [2]                                     # 3 号还在最近 5 个交易日里
    steady = pd.Series([50.0] * 130)
    assert delistings.kind_of(steady) == "acquired"
    assert delistings.kind_of(pd.Series([50.0] * 100 + [20.0] * 30)) == "delisted"     # 半年跌了一半以上
    assert delistings.kind_of(pd.Series([2.0] * 100 + [0.8] * 30)) == "delisted"       # 低于 $1
    assert delistings.kind_of(pd.Series([5.0] * 10)) == "unknown"


def test_compare_adjusted():
    own = pd.DataFrame({"sid": [1, 1, 2, 2], "date": [ts("2024-01-02"), ts("2024-01-03")] * 2, "ret": [0.01, 0.02, 0.0, 0.05]})
    good = Q.compare_adjusted(own, own.assign(ret=own["ret"] + 0.0001), 2)
    assert good.ok and "0 securities off by more than 0.5%" in good.detail
    bad = Q.compare_adjusted(own, own.assign(ret=[0.01, 0.02, 0.0, 0.03]), 2)
    assert not bad.ok and bad.level == "warn" and "sid 2" in bad.detail


# —— 每日更新里的新几步 ——

@pytest.fixture(scope="module")
def updated(store, tmp_path_factory):
    """装到 2023-06-22，再一天一天更新到 2023-07-12：中间 DELISTED 在 2023-06-30 退市。"""
    from quantlab.core.settings import Settings
    tmp = tmp_path_factory.mktemp("b-update")
    settings = Settings(data_root=tmp / "data")
    got, fake = loaded(store, tmp, settings, date(2023, 6, 22), first=date(2022, 1, 3))
    reports = []
    for day in pd.bdate_range("2023-06-23", "2023-07-12"):
        day = day.date()
        from quantlab.data import calendar as cal
        if not cal.is_session(day):
            continue
        fake.today = day
        reports.append(update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None))
        got = Store(got.root, reports[-1].version)
    return got, reports


def test_update_fills_events_estimates_and_sectors(updated, store):
    got, reports = updated
    e = got.read("earnings")
    world = store.read("earnings", where="announce_date >= '2023-06-23' and announce_date <= '2023-07-12'")
    assert len(e[e["announce_date"] >= ts("2023-06-23")]) == len(world)
    r = got.read("ratings")
    w = store.read("ratings", where="date >= '2023-06-21' and date <= '2023-07-12'")
    assert len(r) >= len(w[w["sid"] != K.IPO])
    est = got.read("estimates")
    assert len(est) and (est["date"] == est["known_date"]).all() and est["date"].min() >= ts("2023-06-23")
    assert got.read("sectors")["sid"].nunique() > 0
    names = {c.name for c in reports[-1].checks}
    assert {"adjust.matches_fmp", "statements.fresh", "caps.suspects", "prices.suspects", "rows.jump"} <= names
    adjust = next(c for c in reports[-1].checks if c.name == "adjust.matches_fmp")
    assert adjust.ok, adjust.detail


def test_update_records_the_delisting(updated, store):
    got, reports = updated
    sid = sid_of(got, world_symbol(store, K.DELISTED))
    sec = got.read("securities").set_index("sid")
    assert sec.at[sid, "last_date"] == ts(K.DELIST_DATE)
    d = got.read("delistings").set_index("sid")
    assert d.at[sid, "last_date"] == ts(K.DELIST_DATE) and d.at[sid, "kind"] in ("acquired", "delisted")
    issues = [i for r in reports for i in r.issues if i["kind"] == "delisted"]
    assert [i["sid"] for i in issues] == [sid]


# —— 可疑值和人工复核 ——

def _damaged(store, tmp_path):
    """一家大公司 2024-06-03 到 06-07 的市值乘了 5，2024-09-04 的收盘价成了一半（第二天又回来）。"""
    root = tmp_path / "damaged"
    shutil.copytree(store.root, root)
    s = Store(root)
    caps = s.read("market_cap", where="date >= '2024-01-01'")
    big = int(caps[caps["date"] == ts("2024-06-03")].sort_values("market_cap").iloc[-1]["sid"])
    hit = (caps["sid"] == big) & caps["date"].between(ts("2024-06-03"), ts("2024-06-07"))
    caps.loc[hit, "market_cap"] *= 5
    px = s.read("prices_daily", where="date >= '2024-01-01'")
    spike = (px["sid"] == big) & (px["date"] == ts("2024-09-04"))
    px.loc[spike, ["open", "high", "low", "close"]] *= 0.5
    txn = s.begin("弄坏")
    txn.write("market_cap", caps)
    txn.write("prices_daily", px)
    return Store(root, txn.commit()), big


def test_suspects_find_the_damage_and_verdicts_silence_it(store, tmp_path):
    s, big = _damaged(store, tmp_path)
    reviews = Q.MemoryReviews()
    caps = Q.suspects(s, "cap", reviews, first=date(2024, 5, 1), last=date(2024, 12, 31))
    mine = caps[caps["sid"] == big]
    assert len(mine) == 2                                   # 跳上去的那天（一段 1 天）和跳回来那天……
    first = mine.sort_values("date").iloc[0]
    assert first["date"] == ts("2024-06-03") and "market cap" in first["reason"] and first["symbol"]
    px = Q.suspects(s, "price", reviews, first=date(2024, 8, 1), last=date(2024, 12, 31))
    assert px[px["sid"] == big]["date"].tolist() == [ts("2024-09-04")]
    assert "next day" in px.iloc[0]["reason"]
    for d in mine["date"]:
        reviews.set("cap", big, d.date(), "wrong")
    reviews.set("price", big, date(2024, 9, 4), "wrong")
    assert big not in set(Q.suspects(s, "cap", reviews, first=date(2024, 5, 1), last=date(2024, 12, 31))["sid"])
    assert big not in set(Q.suspects(s, "price", reviews, first=date(2024, 8, 1), last=date(2024, 12, 31))["sid"])
    checks = {c.name: c for c in Q.run_checks(s, date(2024, 9, 6))}
    assert not checks["prices.suspects"].ok and checks["prices.suspects"].level == "warn"
    checks = {c.name: c for c in Q.run_checks(s, date(2024, 9, 6), reviews=reviews)}
    assert checks["prices.suspects"].ok


def test_multi_day_excursion_is_one_suspect_run(store, tmp_path):
    """价格跳到十分之一、停了 3 天才回来（USDE 那样）：3 天连成一段，只出一行；回来的那天不算。"""
    root = tmp_path / "whipsaw"
    shutil.copytree(store.root, root)
    s = Store(root)
    caps = s.read("market_cap", where="date = '2024-03-01'")
    big = int(caps.sort_values("market_cap").iloc[-1]["sid"])
    px = s.read("prices_daily", where="date >= '2024-01-01'")
    bad = (px["sid"] == big) & px["date"].between(ts("2024-03-04"), ts("2024-03-06"))
    px.loc[bad, ["open", "high", "low", "close"]] *= 0.1
    txn = s.begin("弄坏")
    txn.write("prices_daily", px)
    s = Store(root, txn.commit())
    got = Q.suspects(s, "price", Q.MemoryReviews(), first=date(2024, 2, 1), last=date(2024, 4, 30))
    mine = got[got["sid"] == big]
    assert len(mine) == 1 and mine.iloc[0]["days"] == 3
    assert mine.iloc[0]["date"] == ts("2024-03-04") and mine.iloc[0]["last_date"] == ts("2024-03-06")
    assert "3 trading days later" in mine.iloc[0]["reason"]


def test_splits_are_not_jumps(store, monkeypatch):
    """一拆四、十合一当天的原始价格跳变不算可疑：比较用的是拆股调整过的价格。（市值门槛调成 0，小公司也看）"""
    monkeypatch.setattr(Q, "LARGE", 0)
    flagged = Q.flags(store, "price", first=date(2021, 1, 1), last=date(2022, 12, 31))
    assert not set(flagged["sid"]) & {K.SPLIT_4_FOR_1, K.REVERSE_SPLIT}


def test_suspects_on_clean_data_are_empty(store):
    assert Q.suspects(store, "cap", Q.MemoryReviews(), first=date(2024, 1, 1)).empty
    assert Q.suspects(store, "price", Q.MemoryReviews(), first=date(2024, 1, 1)).empty


def test_verdicts_in_the_database(connect, store, tmp_path):
    with connect() as conn:
        Q.set_verdict(conn, "price", 7, date(2024, 7, 2), "wrong", "allen", "坏报价")
        Q.set_verdict(conn, "price", 7, date(2024, 7, 2), "real", "allen", "改主意了")       # 覆盖
        assert Q.set_verdict_range(conn, "cap", 9, date(2024, 7, 1), date(2024, 7, 8), "wrong", "allen") == 5
        Q.set_verdict(conn, "split", 4625, date(2026, 11, 19), "real", "allen", "FMP 改了拆股日")   # 拆股：day 是拆股日
        with pytest.raises(ValueError):
            Q.set_verdict(conn, "cap", 9, date(2024, 7, 1), "maybe", "allen")
    reviews = Q.DbReviews(connect)
    p = reviews.verdicts("price")
    assert p[["sid", "verdict"]].values.tolist() == [[7, "real"]] and p["date"].iloc[0] == ts("2024-07-02")
    assert len(reviews.verdicts("cap")) == 5
    assert reviews.verdicts("split")[["sid", "verdict"]].values.tolist() == [[4625, "real"]]

    from quantlab.data.portal import DataPortal
    mcap = DataPortal(store, date(2024, 7, 9), reviews=reviews).market_cap([9])
    assert mcap["date"].iloc[0] < ts("2024-07-01")         # 判为错的几天被剔除，退回到更早的一天

    with connect() as conn:
        Q.record_checks(conn, date(2024, 7, 9), [Q.CheckResult("prices.coverage", "block", True, "好")], "v1")
        assert Q.record_issues(conn, [{"kind": "new_security", "sid": 3, "detail": {"symbol": "ABC"}}]) == 1
        assert Q.open_issues(conn) == 1
        row = conn.execute("select * from data_checks").fetchone()
    assert (row["name"], row["data_version"], row["ok"]) == ("prices.coverage", "v1", True)


def test_backfill_adds_only_earlier_history_and_resumes(store, tmp_path, settings):
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), first=date(2022, 1, 3))
    spy = sid_of(got, "SPY")
    with pytest.raises(Exception, match="is not before"):
        backfill(got.root, settings, date(2022, 6, 1), fmp=fake.client(), log=lambda m: None)
    before = got.read("prices_daily", where="date >= '2022-01-03'")
    stmts = got.read("statements")
    first = backfill(got.root, settings, FIRST, ("prices", "statements"), fmp=fake.client(), batch=20, budget_gb=1e-9,
                     log=lambda m: None)
    assert first.stopped and first.done["prices"] == 20 and first.left["prices"] > 0
    rest = backfill(got.root, settings, FIRST, fmp=fake.client(), batch=20, log=lambda m: None)
    assert not rest.stopped and all(n == 0 for n in rest.left.values())
    new = Store(got.root, rest.version)
    after = new.read("prices_daily", where="date >= '2022-01-03'")
    pd.testing.assert_frame_equal(before.reset_index(drop=True), after.reset_index(drop=True))     # 已有的不动
    for world_sid in (K.SPY, K.SPLIT_4_FOR_1, K.REVERSE_SPLIT):
        sid = sid_of(new, world_symbol(store, world_sid))
        a = new.read("prices_daily", ["date", "close"], "sid = ? and date < '2022-01-03' order by date", [sid])
        b = store.read("prices_daily", ["date", "close"], "sid = ? and date >= ? and date < '2022-01-03' order by date",
                       [world_sid, FIRST])
        pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True))
    assert new.info("calendar")["min_date"] == str(FIRST)
    splits = new.read("splits", where="sid = ?", params=[sid_of(new, world_symbol(store, K.REVERSE_SPLIT))])
    assert splits["date"].tolist() == [ts(K.REVERSE_SPLIT_DATE)]
    old = stmts.merge(new.read("statements"), on=["sid", "freq", "period_end", "version"], suffixes=("", "_new"))
    assert len(old) == len(stmts) and (old["known_date"] == old["known_date_new"]).all()
    assert len(new.read("statements", where="freq = 'A'")) > 0 and len(new.read("earnings")) > 0
    sec = new.read("securities").set_index("sid")
    assert sec.at[spy, "first_date"] <= ts(FIRST)                        # 上市日期（profile）比回填起点还早
    sect = new.read("sectors")
    assert (sect.drop_duplicates("sid").set_index("sid")["date"] <= sec.loc[sect["sid"].unique(), "first_date"]).all()
    assert not Q.blocking_failures(Q.run_checks(new, date(2022, 12, 30)))


# —— 导入旧缓存 ——

def _legacy_cache(fake: FakeFmp, root, symbols: list[str]):
    """用假 FMP 的回答造一份旧缓存：每次调用一个 JSON 文件，文件名和旧框架一样。"""
    def put(endpoint, name, q):
        folder = root / endpoint
        folder.mkdir(parents=True, exist_ok=True)
        resp = fake._handle(_Request(endpoint, q))
        (folder / f"{name}_1a2b3c4d.json").write_text(json.dumps({"request": endpoint, "status": 200,
                                                                    "data": json.loads(resp.content)}))
    for s in symbols:
        for e in ("income-statement", "balance-sheet-statement", "cash-flow-statement"):
            put(e, f"limit-100_period-quarter_symbol-{s}", {"symbol": s, "period": "quarter", "limit": "100"})
            put(e, f"limit-25_period-annual_symbol-{s}", {"symbol": s, "period": "annual", "limit": "25"})
        put("earnings", f"limit-100_symbol-{s}", {"symbol": s, "limit": "100"})
        put("grades", f"symbol-{s}", {"symbol": s})
        put("splits", f"symbol-{s}", {"symbol": s})
        put("profile", f"symbol-{s}", {"symbol": s})
    (root / "profile" / "broken_symbol-BAD_00000000.json").write_text("{不是 JSON")


class _Request:
    def __init__(self, endpoint, q):
        import httpx
        self.url = httpx.URL(f"https://x/stable/{endpoint}", params=q)


def test_pull_copies_a_version_and_skips_what_is_there(store, tmp_path):
    local = tmp_path / "local"
    r = pull(str(store.root), local, log=lambda m: None)
    assert r.version == store.version and r.downloaded > 0
    mine = Store(local)
    assert mine.version == store.version
    pd.testing.assert_frame_equal(mine.read("prices_daily", where="sid = 1"), store.read("prices_daily", where="sid = 1"))
    again = pull(str(store.root), local, log=lambda m: None)
    assert again.downloaded == 0 and again.skipped == r.downloaded
    part = pull(f"file://{store.root}", tmp_path / "part", tables=["calendar"], log=lambda m: None)
    assert Store(tmp_path / "part").tables() == ["calendar"] and part.version == store.version


def test_pull_refuses_a_corrupted_file(store, tmp_path):
    remote = tmp_path / "remote"
    shutil.copytree(store.root, remote)
    victim = next((remote / "core" / "calendar").rglob("*.parquet"))
    victim.write_bytes(b"x" + victim.read_bytes())
    with pytest.raises(Exception, match="checksum"):
        pull(str(remote), tmp_path / "local", log=lambda m: None)
    assert not (tmp_path / "local" / "CURRENT").exists()


def test_gc_deletes_only_what_no_kept_version_uses(store, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(store.root, root)
    s = Store(root)
    old_files = {p.relative_to(root).as_posix() for p in root.rglob("*.parquet")}
    cal_df = s.read("calendar")
    txn = s.begin("改日历")
    txn.write("calendar", cal_df.assign(is_half_day=False))
    s2 = Store(root, txn.commit())
    replaced = sorted(set(e["path"] for e in s.manifest["tables"]["calendar"]["partitions"].values()))
    now = datetime.now(UTC) + timedelta(days=60)                         # 两个月以后：两个版本都在保留期以外
    plan = gc(root, now=now)
    assert not plan.deleted and s2.version in plan.keep and s.version not in plan.keep
    assert s.version in plan.drop_manifests
    assert set(plan.drop_files) <= old_files
    assert set(replaced) <= set(plan.drop_files)                        # 旧版本里被换掉的日历文件
    done = gc(root, now=now, yes=True)
    assert done.deleted and all(not (root / p).exists() for p in replaced)
    pd.testing.assert_frame_equal(Store(root).read("calendar"), s2.read("calendar"))
    assert Store(root).read("prices_daily", where="sid = 1").shape[0] > 0
    fresh = gc(root, now=datetime.now(UTC))
    assert fresh.drop_files == []                                       # 刚写的文件不删


# —— 汇率 ——

def test_fx_rows_invert_and_keep_sessions():
    from quantlab.data.ingest import fx
    rows = [{"symbol": "USDCAD", "date": "2026-11-13", "price": 1.25}, {"symbol": "USDCAD", "date": "2026-11-14", "price": 9.9},
            {"symbol": "USDCAD", "date": "2026-11-16", "price": 0}, {"symbol": "USDCAD", "date": "2026-11-17", "price": 1.6}]
    r = fx.fx_rows("CAD", rows)
    assert r["date"].tolist() == [ts("2026-11-13"), ts("2026-11-17")]           # 周六和价格为 0 的不要
    assert r["usd_per_unit"].tolist() == pytest.approx([0.8, 0.625]) and (r["known_date"] == r["date"]).all()
    st = pd.DataFrame({"currency": ["USD", "cad", None, "EUR", "CAD", ""]})
    assert fx.used_currencies(st) == ["CAD", "EUR"]


def test_update_and_backfill_fill_fx_and_checks_watch_it(store, tmp_path, settings):
    """装载带上报表里用到的外币的汇率；每日更新重取最近几天；回填补到起点；两项检查看着它。"""
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), first=date(2022, 1, 3))
    world = store.read("fx_daily").set_index(["currency", "date"])["usd_per_unit"]
    mine = got.read("fx_daily")
    assert sorted(mine["currency"].unique()) == ["CAD", "EUR"]
    assert mine["date"].min() == ts("2022-01-03") and mine["date"].dt.weekday.max() <= 4      # 周末那一行丢了
    assert mine.set_index(["currency", "date"])["usd_per_unit"].values == pytest.approx(world.reindex(mine.set_index(["currency", "date"]).index).values)
    day = date(2023, 1, 3)
    fake.today = day
    report = update(got, day, settings, fmp=fake.client(), now=evening(day), log=lambda m: None)
    new = Store(got.root, report.version)
    assert len(new.read("fx_daily", where="date = ?", params=[day])) == 2
    checks = {c.name: c for c in report.checks}
    assert checks["fx.coverage"].ok and "All 2 foreign currencies" in checks["fx.coverage"].detail and checks["fx.jumps"].ok
    rest = backfill(new.root, settings, FIRST, ("fx",), fmp=fake.client(), log=lambda m: None)
    full = Store(new.root, rest.version).read("fx_daily")
    assert full["date"].min() == ts(FIRST) and rest.left["fx"] == 0
    assert len(full) == len(world[(world.index.get_level_values("date") >= ts(FIRST))
                                  & (world.index.get_level_values("date") <= ts(day))])


def test_fx_checks_catch_stale_and_jumping_rates(store, tmp_path):
    root = tmp_path / "fx"
    shutil.copytree(store.root, root)
    s = Store(root)
    f = s.read("fx_daily")
    f = f[~((f["currency"] == "EUR") & (f["date"] > ts("2024-12-20")))]                  # 欧元最后几天没有
    f.loc[(f["currency"] == "CAD") & (f["date"] == ts("2024-12-27")), "usd_per_unit"] *= 1.3
    txn = s.begin("弄坏汇率")
    txn.write("fx_daily", f)
    bad = {c.name: c for c in Q.run_checks(Store(root, txn.commit()), date(2024, 12, 31))}
    assert not bad["fx.coverage"].ok and "EUR" in bad["fx.coverage"].detail and bad["fx.coverage"].level == "warn"
    assert not bad["fx.jumps"].ok and "CAD 12-27 (+29%)" in bad["fx.jumps"].detail      # 前一天的汇率也在动，所以不是正好 +30%


def test_fx_windows_fit_in_one_call_even_with_weekend_rows():
    """FMP 一次最多给 5,000 行；有的货币周末也有行，一年最多约 366 行。每段日期按日历天算不能超过 5,000 天。"""
    from quantlab.data.fmp import date_windows
    from quantlab.data.ingest import fx
    windows = date_windows(date(2006, 1, 1), date(2026, 11, 18), fx.WINDOW)
    assert all((hi - lo).days + 1 <= 5000 for lo, hi in windows) and windows[0][0] == date(2006, 1, 1)


# —— 补退市公司 ——

def test_delisted_candidates_and_identity():
    from quantlab.data.backfill import candidates, match_prices
    rows = [{"symbol": "AAA", "exchange": "NYSE", "delistedDate": "2022-03-01"},
            {"symbol": "AAA", "exchange": "NYSE", "delistedDate": "2015-05-01"},        # 同一个代码更早的一次
            {"symbol": "BBB", "exchange": "LSE", "delistedDate": "2022-03-01"},         # 不是美国的
            {"symbol": "CCC", "exchange": "NASDAQ", "delistedDate": "2030-01-01"},      # 将来
            {"symbol": "DDD", "exchange": "NASDAQ", "delistedDate": "2023-01-05"}]      # 代码现在有人用
    got, skipped = candidates(rows, {"DDD"}, date(2026, 11, 18))
    assert [(x["symbol"], x["_date"]) for x in got] == [("AAA", date(2022, 3, 1))]
    assert skipped == {"delisting date in the future": 1, "symbol now used by another security": 1}
    px = pd.DataFrame({"sid": [1, 1, 1, 2, 2], "date": pd.to_datetime(["2022-02-25", "2022-03-01", "2022-05-01",
                                                                       "2019-01-02", "2019-06-03"]), "close": 1.0})
    kept, ok = match_prices(px, {1: date(2022, 3, 1), 2: date(2022, 3, 1)})
    assert ok == {1} and kept["date"].max() == ts("2022-03-01")      # 2 号退市前半年都没价格：代码被重用了；1 号退市后的截掉


def test_not_really_gone():
    """改了代码、另一类股票：同一家公司另有普通股、价格重叠超过 30 天的不算退市。先后接上的、没有 CIK 的、别家公司的留着。"""
    from quantlab.data.backfill import not_really_gone
    d = pd.to_datetime
    others = pd.DataFrame({"sid": [1, 2], "company_id": ["0000000001", "0000000002"],
                           "first": d(["2006-01-03", "2022-06-01"]), "last": d(["2026-11-18", "2026-11-18"])})
    cand = pd.DataFrame({
        "sid": [10, 11, 12, 13, 14, 15],
        "company_id": ["0000000001",      # 10：MMC 改成 MRSH 那种，旧代码的历史和现在的整段重叠
                       "0000000002",      # 11：改代码时 FMP 把历史拆开了，到 2022-05-31 为止，和 2 号不重叠
                       "0000000003",      # 12、13：同一家的两只都退市了，重叠，只留退市晚的 13
                       "0000000003",
                       "S14",             # 14：没有 CIK
                       "0000000009"],     # 15：别家公司
        "first": d(["2006-01-03", "2010-01-04", "2010-01-04", "2010-01-04", "2010-01-04", "2010-01-04"]),
        "last": d(["2025-01-13", "2022-05-31", "2020-03-02", "2021-03-01", "2021-03-01", "2021-03-01"])})
    assert not_really_gone(cand, others) == {10, 12}
    # 一样晚退市的两只：留 sid 小的
    same = cand.iloc[[2, 3]].assign(last=d(["2021-03-01", "2021-03-01"]))
    assert not_really_gone(same, others.iloc[:0]) == {13}


def test_add_delisted_brings_back_a_company_that_is_gone(store, tmp_path, settings):
    """2023 年底才装载，DELISTED 那家 6 月就退市了，名单上没有它。补退市公司以后它回来了，价格和世界一样，带 last_date 和 delistings。"""
    from quantlab.data.backfill import add_delisted
    got, fake = loaded(store, tmp_path, settings, date(2023, 12, 29), first=date(2023, 1, 3))
    gone = world_symbol(store, K.DELISTED)
    assert got.read("symbols", where="symbol_fmp = ?", params=[gone]).empty
    report = add_delisted(got.root, settings, date(2021, 1, 4), fmp=fake.client(), log=lambda m: None)
    assert report.added == 1 and report.left == 0
    new = Store(got.root, report.version)
    sid = sid_of(new, gone)
    sec = new.read("securities").set_index("sid")
    assert sec.at[sid, "last_date"] == ts(K.DELIST_DATE) and sec.at[sid, "first_date"] == ts("2021-01-04")
    assert new.read("symbols", where="sid = ?", params=[sid])["end_date"].iloc[0] == ts(K.DELIST_DATE)
    a = new.read("prices_daily", ["date", "close"], "sid = ? order by date", [sid])
    b = store.read("prices_daily", ["date", "close"], "sid = ? and date >= '2021-01-04' order by date", [K.DELISTED])
    pd.testing.assert_frame_equal(a.reset_index(drop=True), b.reset_index(drop=True))
    d = new.read("delistings").set_index("sid")
    assert d.at[sid, "last_date"] == ts(K.DELIST_DATE)
    assert len(new.read("statements", where="sid = ?", params=[sid])) > 0
    again = add_delisted(new.root, settings, date(2021, 1, 4), fmp=fake.client(), log=lambda m: None)
    assert again.added == 0 and again.version == new.version                  # 做过的不再做
    assert not Q.blocking_failures(Q.run_checks(new, date(2023, 12, 29)))
    from quantlab.data.update import tracked_symbols
    assert gone not in tracked_symbols(new.read("securities"), new.read("symbols"))    # 每日更新不再取它


def test_a_stuck_split_waits_in_the_review_queue(connect):
    """拆股检查卡住时存下的拆股（data_checks.items）进复核队列；判过了、或者最近一次检查通过了，就不在队列里。"""
    sos = {"kind": "split", "sid": 4625, "symbol": "SOS", "day": "2026-11-19", "ratio": 0.05, "close": 0.15,
           "prev_close": 0.16, "move": 0.047}
    other = {**sos, "sid": 7, "symbol": "X"}
    stuck = Q.CheckResult("splits.consistent", "block", False, "2 次拆股的价格没有按比例跳变", (sos, other))
    with connect() as conn:
        Q.record_checks(conn, date(2026, 11, 24), [stuck, Q.CheckResult("prices.coverage", "block", True, "都有")])
        row = conn.execute("select items from data_checks where name = 'prices.coverage'").fetchone()
        assert row["items"] is None                                    # 没有 items 的写空
        q = Q.pending_splits(conn, Q.DbReviews(connect))
        assert q[["sid", "symbol", "value", "days"]].values.tolist() == [[4625, "SOS", 0.05, 1], [7, "X", 0.05, 1]]
        assert q["date"].iloc[0] == q["last_date"].iloc[0] == ts("2026-11-19") and "0.05" in q["reason"].iloc[0]
    with connect() as conn:
        Q.set_verdict(conn, "split", 4625, date(2026, 11, 19), "real", "allen")
    with connect() as conn:
        assert Q.pending_splits(conn, Q.DbReviews(connect))["sid"].tolist() == [7]
        Q.record_checks(conn, date(2026, 11, 25), [Q.CheckResult("splits.consistent", "block", True, "放行了")])
        assert Q.pending_splits(conn, Q.DbReviews(connect)).empty


def test_blocked_says_where_the_update_is_stuck_and_how_to_release(connect):
    """卡住了：最近一次检查有阻断级没过、又没提交。说清是哪天、没提交几次、哪几项、怎么放行、哪几条还没判；提交了就不算卡住。"""
    sos = {"kind": "split", "sid": 4625, "symbol": "SOS", "day": "2026-11-19", "ratio": 0.05, "close": 0.15,
           "prev_close": 0.16, "move": 0.047}
    with connect() as conn:
        assert Q.blocked(conn) is None
        Q.record_checks(conn, date(2026, 11, 20), [Q.CheckResult("prices.coverage", "block", True, "都有")], "v1")
    with connect() as conn:
        assert Q.blocked(conn) is None                                   # 提交了
    for _ in range(2):                                                    # 每 30 分钟重试一次，每次一个事务
        with connect() as conn:
            Q.record_checks(conn, date(2026, 11, 24), [
                Q.CheckResult("splits.consistent", "block", False, "1 次拆股的价格没有按比例跳变", (sos,)),
                Q.CheckResult("prices.coverage", "block", False, "少了一半"),
                Q.CheckResult("caps.suspects", "warn", False, "有可疑市值")])
    with connect() as conn:
        b = Q.blocked(conn)
    assert (b["day"], b["attempts"], b["pending"]) == (date(2026, 11, 24), 2, 1)
    assert [(c["name"], c["fix"]) for c in b["checks"]] == [("splits.consistent", "review"), ("prices.coverage", "wait")]
    assert b["checks"][0]["items"][0]["verdict"] is None and "not reviewed" in Q.describe_blocked(b)
    with connect() as conn:
        Q.set_verdict(conn, "split", 4625, date(2026, 11, 19), "real", "allen")
    with connect() as conn:
        b = Q.blocked(conn)
        assert b["pending"] == 0 and b["checks"][0]["items"][0]["verdict"] == "real"
        assert "reviewed: real" in Q.describe_blocked(b)
        Q.record_checks(conn, date(2026, 11, 24), [Q.CheckResult("splits.consistent", "block", True, "判过了")], "v2")
    with connect() as conn:
        assert Q.blocked(conn) is None
    assert "not blocked" in Q.describe_blocked(None)


def test_the_same_open_issue_is_recorded_once(connect):
    """流水线每 30 分钟重试、拆股待定每天重取都会再报一遍：一模一样的没处理问题只记一条；处理了以后再出现就再记。"""
    pending = {"kind": "split_pending", "sid": 4625, "detail": {"fmp_date": "2026-11-19", "ratio": 0.05}}
    with connect() as conn:
        assert Q.record_issues(conn, [pending, {"kind": "fx_missing", "sid": None, "detail": {"currency": "ARS"}}]) == 2
        assert Q.record_issues(conn, [pending, {"kind": "fx_missing", "sid": None, "detail": {"currency": "ARS"}}]) == 0
        assert Q.record_issues(conn, [{**pending, "detail": {"fmp_date": "2026-11-20", "ratio": 0.05}}]) == 1   # 详情不同
        conn.execute("update data_issues set status = 'resolved' where kind = 'fx_missing'")
        assert Q.record_issues(conn, [{"kind": "fx_missing", "sid": None, "detail": {"currency": "ARS"}}]) == 1
        assert Q.open_issues(conn) == 3


def test_blocked_shows_open_issues_of_the_same_security(connect):
    """卡住的拆股旁边带上同一只证券还没处理的问题（比如几天前记下的拆股待定），发现 → 判 → 放行串在一起。"""
    sos = {"kind": "split", "sid": 4625, "symbol": "SOS", "day": "2026-11-19", "ratio": 0.05, "close": 0.15,
           "prev_close": 0.16, "move": 0.047}
    with connect() as conn:
        Q.record_issues(conn, [{"kind": "split_pending", "sid": 4625, "detail": {"fmp_date": "2026-11-19"}},
                               {"kind": "new_security", "sid": 9, "detail": {"symbol": "NEWCO"}}])
        Q.record_checks(conn, date(2026, 11, 24), [Q.CheckResult("splits.consistent", "block", False, "卡住了", (sos,))])
    with connect() as conn:
        b = Q.blocked(conn)
    [item] = b["checks"][0]["items"]
    assert [x["kind"] for x in item["issues"]] == ["split_pending"]
    assert "split_pending" in Q.describe_blocked(b)
