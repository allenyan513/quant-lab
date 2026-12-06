"""The transform of five tables, the new daily-update steps, suspicious values and manual review, backfill, sync and cleanup, adding delisted companies."""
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
from quantlab.data.sync import gc, pull, pull_raw, raw_names, remote_of
from quantlab.data.update import update
from quantlab.testing import cases as K


def ts(d):
    return pd.Timestamp(d)


# -- Transform: pure functions --

def test_earnings_known_two_sessions_after_and_only_announced():
    rows = [{"date": "2024-05-02", "epsActual": 1.5, "epsEstimated": 1.4, "revenueActual": 100, "revenueEstimated": 99},
            {"date": "2024-08-01", "epsActual": None, "epsEstimated": 1.6},          # not announced yet
            {"date": "2024-05-03", "epsActual": 2.0}]                                 # announced on a Friday
    e = earnings.earning_rows(7, rows)
    assert e["announce_date"].tolist() == [ts("2024-05-02"), ts("2024-05-03")]
    assert e["known_date"].tolist() == [ts("2024-05-06"), ts("2024-05-07")]          # the 2nd trading day (skipping the weekend)
    assert e["when"].isna().all() and e["period_end"].isna().all()
    assert e["revenue_actual"].iloc[0] == 100 and pd.isna(e["revenue_estimate"].iloc[1])


def test_ratings_take_the_new_york_day_and_late_news_counts_next_session():
    rows = [{"date": "2024-05-04", "gradingCompany": "Firm A", "previousGrade": "Hold", "newGrade": "Buy", "action": "upgrade"},
            {"publishedDate": "2024-05-06T21:30:00.000Z", "gradingCompany": "Firm B", "newGrade": "Sell", "action": "downgrade"},
            {"publishedDate": "2024-05-06T13:00:00.000Z", "gradingCompany": "Firm C", "newGrade": "Buy", "action": "initialise"},
            {"date": "2024-05-06", "gradingCompany": "", "newGrade": "Buy"}]           # no firm name
    r = ratings.rating_rows(3, rows).set_index("firm")
    assert list(r.index) == ["Firm A", "Firm B", "Firm C"]
    assert r.at["Firm A", "known_date"] == ts("2024-05-06")                                 # a Saturday grade is known on Monday
    assert r.at["Firm B", "date"] == ts("2024-05-06") and r.at["Firm B", "known_date"] == ts("2024-05-07")   # US Eastern 17:30
    assert r.at["Firm C", "known_date"] == ts("2024-05-06") and r.at["Firm C", "from_grade"] is None


def test_estimates_snapshot_is_dated_the_day_we_saw_it():
    rows = [{"date": "2027-06-30", "epsAvg": 2.0, "epsHigh": 2.5, "epsLow": 1.5, "revenueAvg": 10, "numAnalystsEps": 12},
            {"date": "2026-09-30", "epsAvg": 1.8, "revenueAvg": 9, "numAnalystsEps": 10},
            {"date": "2025-12-31", "epsAvg": 1.0, "revenueAvg": 8}]                     # too early: it is the "last value", not wanted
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
    assert delistings.stale(last, sessions) == [2]                                     # sid 3 is still within the last 5 trading days
    steady = pd.Series([50.0] * 130)
    assert delistings.kind_of(steady) == "acquired"
    assert delistings.kind_of(pd.Series([50.0] * 100 + [20.0] * 30)) == "delisted"     # fell by more than half in six months
    assert delistings.kind_of(pd.Series([2.0] * 100 + [0.8] * 30)) == "delisted"       # below $1
    assert delistings.kind_of(pd.Series([5.0] * 10)) == "unknown"


def test_a_price_stopped_60_days_ago_or_more_is_still_flagged(fresh_store):
    """#369: _delistings read only the last 60 days of prices, so a tracked security silent for longer never showed up:
    no price_gap issue if still listed, no delisting if gone. And the closes for its kind were read only 270 days back."""
    from quantlab.data.ingest import Context
    from quantlab.data.update import _delistings, tracked_symbols
    s, day = fresh_store, date(2024, 12, 31)
    halted, gone = K.DIVIDEND_PAYER, K.NO_STATEMENTS        # still listed, last price 2024-09-30; delisted, last 2023-12-29
    txn = s.begin("cut two price series")
    px = s.read("prices_daily", partitions=["2024"])
    txn.write("prices_daily", px[~((px["sid"] == halted) & (px["date"] > ts("2024-09-30"))) & (px["sid"] != gone)],
              partition="2024")
    symbols = tracked_symbols(s.read("securities"), s.read("symbols"))
    symbol_of = {sid: sym for sym, sid in symbols.items()}
    ctx = Context(store=s, txn=txn, fmp=None, day=day, log=lambda m: None)
    _delistings(ctx, symbols, listed=set(symbols) - {symbol_of[gone]})
    try:
        assert [(i["kind"], i["sid"], i["detail"]["last_price"]) for i in ctx.issues if i["kind"] == "price_gap"] == \
            [("price_gap", halted, "2024-09-30")]
        d = txn.preview().read("delistings").set_index("sid")
        assert d.at[gone, "last_date"] == d.at[gone, "known_date"] == ts("2023-12-29")
        assert d.at[gone, "kind"] != "unknown"                                # judged on its last half year of closes
        assert halted not in d.index
    finally:
        txn.abort()


def test_compare_adjusted():
    own = pd.DataFrame({"sid": [1, 1, 2, 2], "date": [ts("2024-01-02"), ts("2024-01-03")] * 2, "ret": [0.01, 0.02, 0.0, 0.05]})
    good = Q.compare_adjusted(own, own.assign(ret=own["ret"] + 0.0001), 2)
    assert good.ok and "0 securities off by more than 0.5%" in good.detail
    bad = Q.compare_adjusted(own, own.assign(ret=[0.01, 0.02, 0.0, 0.03]), 2)
    assert not bad.ok and bad.level == "warn" and "sid 2" in bad.detail


# -- New steps in the daily update --

@pytest.fixture(scope="module")
def updated(store, tmp_path_factory):
    """Load up to 2023-06-22, then update day by day to 2023-07-12: DELISTED is delisted on 2023-06-30 in between."""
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


@pytest.mark.slow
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


@pytest.mark.slow
def test_update_records_the_delisting(updated, store):
    got, reports = updated
    sid = sid_of(got, world_symbol(store, K.DELISTED))
    sec = got.read("securities").set_index("sid")
    assert sec.at[sid, "last_date"] == ts(K.DELIST_DATE)
    d = got.read("delistings").set_index("sid")
    assert d.at[sid, "last_date"] == ts(K.DELIST_DATE) and d.at[sid, "kind"] in ("acquired", "delisted")
    issues = [i for r in reports for i in r.issues if i["kind"] == "delisted"]
    assert [i["sid"] for i in issues] == [sid]


# -- Suspicious values and manual review --

def _damaged(store, tmp_path):
    """A large company's market cap is multiplied by 5 from 2024-06-03 to 06-07, and the close on 2024-09-04 is halved (back the next day)."""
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
    txn = s.begin("break it")
    txn.write("market_cap", caps)
    txn.write("prices_daily", px)
    return Store(root, txn.commit()), big


def test_suspects_find_the_damage_and_verdicts_silence_it(store, tmp_path):
    s, big = _damaged(store, tmp_path)
    reviews = Q.MemoryReviews()
    caps = Q.suspects(s, "cap", reviews, first=date(2024, 5, 1), last=date(2024, 12, 31))
    mine = caps[caps["sid"] == big]
    assert len(mine) == 2                                   # the day it jumped up (a run of 1 day) and the day it came back...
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
    """Price drops to a tenth and stays 3 days before coming back (like USDE): the 3 days form one run and give one row; the day it comes back does not count."""
    root = tmp_path / "whipsaw"
    shutil.copytree(store.root, root)
    s = Store(root)
    caps = s.read("market_cap", where="date = '2024-03-01'")
    big = int(caps.sort_values("market_cap").iloc[-1]["sid"])
    px = s.read("prices_daily", where="date >= '2024-01-01'")
    bad = (px["sid"] == big) & px["date"].between(ts("2024-03-04"), ts("2024-03-06"))
    px.loc[bad, ["open", "high", "low", "close"]] *= 0.1
    txn = s.begin("break it")
    txn.write("prices_daily", px)
    s = Store(root, txn.commit())
    got = Q.suspects(s, "price", Q.MemoryReviews(), first=date(2024, 2, 1), last=date(2024, 4, 30))
    mine = got[got["sid"] == big]
    assert len(mine) == 1 and mine.iloc[0]["days"] == 3
    assert mine.iloc[0]["date"] == ts("2024-03-04") and mine.iloc[0]["last_date"] == ts("2024-03-06")
    assert "3 trading days later" in mine.iloc[0]["reason"]


def test_splits_are_not_jumps(store, monkeypatch):
    """The raw price jump on the day of a 4-for-1 split or a 1-for-10 reverse split is not suspicious: the comparison uses split-adjusted prices. (The market cap threshold is set to 0, so small companies are checked too.)"""
    monkeypatch.setattr(Q, "LARGE", 0)
    flagged = Q.flags(store, "price", first=date(2021, 1, 1), last=date(2022, 12, 31))
    assert not set(flagged["sid"]) & {K.SPLIT_4_FOR_1, K.REVERSE_SPLIT}


def test_suspects_on_clean_data_are_empty(store):
    assert Q.suspects(store, "cap", Q.MemoryReviews(), first=date(2024, 1, 1)).empty
    assert Q.suspects(store, "price", Q.MemoryReviews(), first=date(2024, 1, 1)).empty


def test_verdicts_in_the_database(connect, store, tmp_path):
    with connect() as conn:
        Q.set_verdict(conn, "price", 7, date(2024, 7, 2), "wrong", "allen", "bad quote")
        Q.set_verdict(conn, "price", 7, date(2024, 7, 2), "real", "allen", "changed my mind")       # overwrite
        assert Q.set_verdict_range(conn, "cap", 9, date(2024, 7, 1), date(2024, 7, 8), "wrong", "allen") == 5
        Q.set_verdict(conn, "split", 4625, date(2026, 11, 19), "real", "allen", "FMP changed the split date")   # split: day is the split date
        with pytest.raises(ValueError):
            Q.set_verdict(conn, "cap", 9, date(2024, 7, 1), "maybe", "allen")
    reviews = Q.DbReviews(connect)
    p = reviews.verdicts("price")
    assert p[["sid", "verdict"]].values.tolist() == [[7, "real"]] and p["date"].iloc[0] == ts("2024-07-02")
    assert len(reviews.verdicts("cap")) == 5
    assert reviews.verdicts("split")[["sid", "verdict"]].values.tolist() == [[4625, "real"]]

    from quantlab.data.portal import DataPortal
    mcap = DataPortal(store, date(2024, 7, 9), reviews=reviews).market_cap([9])
    assert mcap["date"].iloc[0] < ts("2024-07-01")         # the days judged wrong are dropped, falling back to an earlier day

    with connect() as conn:
        Q.record_checks(conn, date(2024, 7, 9), [Q.CheckResult("prices.coverage", "block", True, "ok")], "v1")
        assert Q.record_issues(conn, [{"kind": "new_security", "sid": 3, "detail": {"symbol": "ABC"}}]) == 1
        assert Q.open_issues(conn) == 1
        row = conn.execute("select * from data_checks").fetchone()
    assert (row["name"], row["data_version"], row["ok"]) == ("prices.coverage", "v1", True)


@pytest.mark.slow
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
    pd.testing.assert_frame_equal(before.reset_index(drop=True), after.reset_index(drop=True))     # existing ones are untouched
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
    assert sec.at[spy, "first_date"] <= ts(FIRST)                        # the listing date (profile) is even earlier than the backfill start
    sect = new.read("sectors")
    assert (sect.drop_duplicates("sid").set_index("sid")["date"] <= sec.loc[sect["sid"].unique(), "first_date"]).all()
    assert not Q.blocking_failures(Q.run_checks(new, date(2022, 12, 30)))


# -- Import the old cache --

def _legacy_cache(fake: FakeFmp, root, symbols: list[str]):
    """Build an old cache from the fake FMP's answers: one JSON file per call, with the same file names as the old framework."""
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
    (root / "profile" / "broken_symbol-BAD_00000000.json").write_text("{not JSON")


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


def test_two_commits_in_the_same_second_keep_both_archives(fresh_store, monkeypatch):
    """#369: raw names are <second>-<number within the commit>, and an existing file is not overwritten, so the second of
    two commits in the same second lost its responses (load batches on fast data)."""
    import quantlab.data.store as store_module

    class Frozen(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2026, 12, 6, 22, 0, 0, tzinfo=tz)
    monkeypatch.setattr(store_module, "datetime", Frozen)
    s = fresh_store
    for symbol in ("AAA", "BBB"):
        txn = s.begin(f"archive {symbol}")
        txn.raw("profile", [{"params": {"symbol": symbol}, "data": []}])
        s = Store(s.root, txn.commit())
    files = sorted((s.root / "raw" / "fmp" / "profile").glob("20261206T220000Z-*.jsonl.gz"))
    assert [f.name for f in files] == ["20261206T220000Z-0000.jsonl.gz", "20261206T220000Z-0001.jsonl.gz"]
    import gzip
    assert sorted(json.loads(gzip.decompress(f.read_bytes()))["params"]["symbol"] for f in files) == ["AAA", "BBB"]


def test_pull_raw_takes_what_the_store_archived_filtered_by_endpoint_and_day(store, tmp_path):
    """ql data pull --raw: the names Store.raw writes are the names pull_raw finds; progress files are not responses."""
    remote = tmp_path / "remote"
    shutil.copytree(store.root, remote)
    txn = Store(remote).begin("archive two responses")
    txn.raw("historical-price-eod/non-split-adjusted", [{"symbol": "AAA", "close": 1.0}])
    txn.raw("profile", [{"symbol": "AAA"}])
    txn.commit()
    old = remote / "raw" / "fmp" / "profile" / "20240102T220000Z-0000.jsonl.gz"
    old.write_bytes((next((remote / "raw" / "fmp" / "profile").glob("*.jsonl.gz"))).read_bytes())
    (remote / "raw" / "_load.json").write_text("{}")
    src = remote_of(str(remote))
    today = datetime.now(UTC).date()
    assert len(raw_names(src)) == 3                                               # _load.json is not an archived response
    assert [n.split("/")[2] for n in raw_names(src, ["historical-price-eod"])] == ["historical-price-eod"]
    assert raw_names(src, ["profile"], last=date(2024, 1, 2)) == ["raw/fmp/profile/20240102T220000Z-0000.jsonl.gz"]
    assert len(raw_names(src, first=today)) == 2
    local = tmp_path / "local"
    got = pull_raw(src, local, ["profile"], log=lambda m: None)
    assert got.downloaded == 2 and got.endpoints == ["profile"] and not (local / "raw" / "fmp" / "historical-price-eod").exists()
    assert pull_raw(src, local, log=lambda m: None).downloaded == 1                 # only the one not here yet
    old.write_bytes(old.read_bytes()[:10])                                         # a broken copy on the remote
    (local / old.relative_to(remote)).unlink()
    with pytest.raises(Exception, match="gzip"):
        pull_raw(src, local, ["profile"], log=lambda m: None)
    assert not (local / old.relative_to(remote)).exists()


def test_gc_deletes_only_what_no_kept_version_uses(store, tmp_path):
    root = tmp_path / "data"
    shutil.copytree(store.root, root)
    s = Store(root)
    old_files = {p.relative_to(root).as_posix() for p in root.rglob("*.parquet")}
    cal_df = s.read("calendar")
    txn = s.begin("change calendar")
    txn.write("calendar", cal_df.assign(is_half_day=False))
    s2 = Store(root, txn.commit())
    replaced = sorted(set(e["path"] for e in s.manifest["tables"]["calendar"]["partitions"].values()))
    now = datetime.now(UTC) + timedelta(days=60)                         # two months later: both versions are outside the retention period
    plan = gc(root, now=now)
    assert not plan.deleted and s2.version in plan.keep and s.version not in plan.keep
    assert s.version in plan.drop_manifests
    assert set(plan.drop_files) <= old_files
    assert set(replaced) <= set(plan.drop_files)                        # calendar files replaced in the old version
    done = gc(root, now=now, yes=True)
    assert done.deleted and all(not (root / p).exists() for p in replaced)
    pd.testing.assert_frame_equal(Store(root).read("calendar"), s2.read("calendar"))
    assert Store(root).read("prices_daily", where="sid = 1").shape[0] > 0
    fresh = gc(root, now=datetime.now(UTC))
    assert fresh.drop_files == []                                       # files just written are not deleted


# -- FX rates --

def test_fx_rows_invert_and_keep_sessions():
    from quantlab.data.ingest import fx
    rows = [{"symbol": "USDCAD", "date": "2026-11-13", "price": 1.25}, {"symbol": "USDCAD", "date": "2026-11-14", "price": 9.9},
            {"symbol": "USDCAD", "date": "2026-11-16", "price": 0}, {"symbol": "USDCAD", "date": "2026-11-17", "price": 1.6}]
    r = fx.fx_rows("CAD", rows)
    assert r["date"].tolist() == [ts("2026-11-13"), ts("2026-11-17")]           # Saturday and zero-price rows are dropped
    assert r["usd_per_unit"].tolist() == pytest.approx([0.8, 0.625]) and (r["known_date"] == r["date"]).all()
    st = pd.DataFrame({"currency": ["USD", "cad", None, "EUR", "CAD", ""]})
    assert fx.used_currencies(st) == ["CAD", "EUR"]


@pytest.mark.slow
def test_update_and_backfill_fill_fx_and_checks_watch_it(store, tmp_path, settings):
    """Loading brings the FX rates of the foreign currencies used in the statements; the daily update refetches the last few days; backfill fills back to the start; two checks watch it."""
    got, fake = loaded(store, tmp_path, settings, date(2022, 12, 30), first=date(2022, 1, 3))
    world = store.read("fx_daily").set_index(["currency", "date"])["usd_per_unit"]
    mine = got.read("fx_daily")
    assert sorted(mine["currency"].unique()) == ["CAD", "EUR"]
    assert mine["date"].min() == ts("2022-01-03") and mine["date"].dt.weekday.max() <= 4      # the weekend row was dropped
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
    assert fake.unarchived(got.root) == []                   # #369: the FX backfill's responses were not archived


def test_fx_checks_catch_stale_and_jumping_rates(store, tmp_path):
    root = tmp_path / "fx"
    shutil.copytree(store.root, root)
    s = Store(root)
    f = s.read("fx_daily")
    f = f[~((f["currency"] == "EUR") & (f["date"] > ts("2024-12-20")))]                  # the last few days of EUR are missing
    f.loc[(f["currency"] == "CAD") & (f["date"] == ts("2024-12-27")), "usd_per_unit"] *= 1.3
    txn = s.begin("break fx rates")
    txn.write("fx_daily", f)
    bad = {c.name: c for c in Q.run_checks(Store(root, txn.commit()), date(2024, 12, 31))}
    assert not bad["fx.coverage"].ok and "EUR" in bad["fx.coverage"].detail and bad["fx.coverage"].level == "warn"
    assert not bad["fx.jumps"].ok and "CAD 12-27 (+29%)" in bad["fx.jumps"].detail      # the previous day's rate moved too, so it is not exactly +30%


def test_fx_windows_fit_in_one_call_even_with_weekend_rows():
    """FMP returns at most 5,000 rows per call; some currencies have weekend rows too, up to about 366 rows a year. Each date range, counted in calendar days, must not exceed 5,000 days."""
    from quantlab.data.fmp import date_windows
    from quantlab.data.ingest import fx
    windows = date_windows(date(2006, 1, 1), date(2026, 11, 18), fx.WINDOW)
    assert all((hi - lo).days + 1 <= 5000 for lo, hi in windows) and windows[0][0] == date(2006, 1, 1)


# -- Add delisted companies --

def test_delisted_candidates_and_identity():
    from quantlab.data.backfill import candidates, match_prices
    rows = [{"symbol": "AAA", "exchange": "NYSE", "delistedDate": "2022-03-01"},
            {"symbol": "AAA", "exchange": "NYSE", "delistedDate": "2015-05-01"},        # an earlier delisting of the same ticker
            {"symbol": "BBB", "exchange": "LSE", "delistedDate": "2022-03-01"},         # not a US exchange
            {"symbol": "CCC", "exchange": "NASDAQ", "delistedDate": "2030-01-01"},      # in the future
            {"symbol": "DDD", "exchange": "NASDAQ", "delistedDate": "2023-01-05"}]      # the ticker is in use now
    got, skipped = candidates(rows, {"DDD"}, date(2026, 11, 18))
    assert [(x["symbol"], x["_date"]) for x in got] == [("AAA", date(2022, 3, 1))]
    assert skipped == {"delisting date in the future": 1, "symbol now used by another security": 1}
    px = pd.DataFrame({"sid": [1, 1, 1, 2, 2], "date": pd.to_datetime(["2022-02-25", "2022-03-01", "2022-05-01",
                                                                       "2019-01-02", "2019-06-03"]), "close": 1.0})
    kept, ok = match_prices(px, {1: date(2022, 3, 1), 2: date(2022, 3, 1)})
    assert ok == {1} and kept["date"].max() == ts("2022-03-01")      # sid 2 had no prices for half a year before delisting: the ticker was reused; rows after sid 1's delisting are cut


def test_not_really_gone():
    """Ticker changed, or another share class: if the same company has a common stock with prices overlapping more than 30 days, it does not count as delisted. Ones that follow on one after another, ones without a CIK, and other companies' are kept."""
    from quantlab.data.backfill import not_really_gone
    d = pd.to_datetime
    others = pd.DataFrame({"sid": [1, 2], "company_id": ["0000000001", "0000000002"],
                           "first": d(["2006-01-03", "2022-06-01"]), "last": d(["2026-11-18", "2026-11-18"])})
    cand = pd.DataFrame({
        "sid": [10, 11, 12, 13, 14, 15],
        "company_id": ["0000000001",      # 10: like MMC becoming MRSH, the old ticker's history fully overlaps the current one
                       "0000000002",      # 11: FMP split the history when the ticker changed, up to 2022-05-31, not overlapping sid 2
                       "0000000003",      # 12 and 13: both of the same company are delisted and overlap, keep only the later-delisted 13
                       "0000000003",
                       "S14",             # 14: no CIK
                       "0000000009"],     # 15: another company
        "first": d(["2006-01-03", "2010-01-04", "2010-01-04", "2010-01-04", "2010-01-04", "2010-01-04"]),
        "last": d(["2025-01-13", "2022-05-31", "2020-03-02", "2021-03-01", "2021-03-01", "2021-03-01"])})
    assert not_really_gone(cand, others) == {10, 12}
    # the two delisted at the same time: keep the smaller sid
    same = cand.iloc[[2, 3]].assign(last=d(["2021-03-01", "2021-03-01"]))
    assert not_really_gone(same, others.iloc[:0]) == {13}


@pytest.mark.slow
def test_add_delisted_brings_back_a_company_that_is_gone(store, tmp_path, settings):
    """Loaded only at the end of 2023; the DELISTED company was delisted in June and is not on the list. After adding delisted companies it comes back, with prices equal to the world's, plus last_date and delistings."""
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
    assert fake.unarchived(got.root) == []                   # #369: the delisted list, profiles and prices were not archived
    again = add_delisted(new.root, settings, date(2021, 1, 4), fmp=fake.client(), log=lambda m: None)
    assert again.added == 0 and again.version == new.version                  # done ones are not redone
    assert not Q.blocking_failures(Q.run_checks(new, date(2023, 12, 29)))
    from quantlab.data.update import tracked_symbols
    assert gone not in tracked_symbols(new.read("securities"), new.read("symbols"))    # the daily update no longer fetches it


def test_a_stuck_split_waits_in_the_review_queue(connect):
    """Splits saved when the split check is blocked (data_checks.items) go into the review queue; once judged, or when the latest check passed, they are not in the queue."""
    sos = {"kind": "split", "sid": 4625, "symbol": "SOS", "day": "2026-11-19", "ratio": 0.05, "close": 0.15,
           "prev_close": 0.16, "move": 0.047}
    other = {**sos, "sid": 7, "symbol": "X"}
    stuck = Q.CheckResult("splits.consistent", "block", False, "2 splits whose prices did not jump in proportion", (sos, other))
    with connect() as conn:
        Q.record_checks(conn, date(2026, 11, 24), [stuck, Q.CheckResult("prices.coverage", "block", True, "all present")])
        row = conn.execute("select items from data_checks where name = 'prices.coverage'").fetchone()
        assert row["items"] is None                                    # a check with no items is written as null
        q = Q.pending_splits(conn, Q.DbReviews(connect))
        assert q[["sid", "symbol", "value", "days"]].values.tolist() == [[4625, "SOS", 0.05, 1], [7, "X", 0.05, 1]]
        assert q["date"].iloc[0] == q["last_date"].iloc[0] == ts("2026-11-19") and "0.05" in q["reason"].iloc[0]
    with connect() as conn:
        Q.set_verdict(conn, "split", 4625, date(2026, 11, 19), "real", "allen")
    with connect() as conn:
        assert Q.pending_splits(conn, Q.DbReviews(connect))["sid"].tolist() == [7]
        Q.record_checks(conn, date(2026, 11, 25), [Q.CheckResult("splits.consistent", "block", True, "let through")])
        assert Q.pending_splits(conn, Q.DbReviews(connect)).empty


def test_blocked_says_where_the_update_is_stuck_and_how_to_release(connect):
    """Blocked: the latest check has a blocking failure and was not committed. Says which day, how many times uncommitted, which items, how to let it through, which are not yet judged; once committed it is not blocked."""
    sos = {"kind": "split", "sid": 4625, "symbol": "SOS", "day": "2026-11-19", "ratio": 0.05, "close": 0.15,
           "prev_close": 0.16, "move": 0.047}
    with connect() as conn:
        assert Q.blocked(conn) is None
        Q.record_checks(conn, date(2026, 11, 20), [Q.CheckResult("prices.coverage", "block", True, "all present")], "v1")
    with connect() as conn:
        assert Q.blocked(conn) is None                                   # committed
    for _ in range(2):                                                    # retry every 30 minutes, one transaction each
        with connect() as conn:
            Q.record_checks(conn, date(2026, 11, 24), [
                Q.CheckResult("splits.consistent", "block", False, "1 split whose price did not jump in proportion", (sos,)),
                Q.CheckResult("prices.coverage", "block", False, "half missing"),
                Q.CheckResult("caps.suspects", "warn", False, "suspicious market caps")])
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
        Q.record_checks(conn, date(2026, 11, 24), [Q.CheckResult("splits.consistent", "block", True, "judged")], "v2")
    with connect() as conn:
        assert Q.blocked(conn) is None
    assert "not blocked" in Q.describe_blocked(None)


def test_the_same_open_issue_is_recorded_once(connect):
    """The pipeline retries every 30 minutes and pending splits are refetched daily, so the same thing is reported again: an identical unhandled issue is recorded once; if it reappears after being handled, it is recorded again."""
    pending = {"kind": "split_pending", "sid": 4625, "detail": {"fmp_date": "2026-11-19", "ratio": 0.05}}
    with connect() as conn:
        assert Q.record_issues(conn, [pending, {"kind": "fx_missing", "sid": None, "detail": {"currency": "ARS"}}]) == 2
        assert Q.record_issues(conn, [pending, {"kind": "fx_missing", "sid": None, "detail": {"currency": "ARS"}}]) == 0
        assert Q.record_issues(conn, [{**pending, "detail": {"fmp_date": "2026-11-20", "ratio": 0.05}}]) == 1   # different detail
        conn.execute("update data_issues set status = 'resolved' where kind = 'fx_missing'")
        assert Q.record_issues(conn, [{"kind": "fx_missing", "sid": None, "detail": {"currency": "ARS"}}]) == 1
        assert Q.open_issues(conn) == 3


def test_blocked_shows_open_issues_of_the_same_security(connect):
    """Next to a blocked split, the open issues of the same security (such as a pending split recorded a few days ago) are shown; discover -> judge -> let through are chained together."""
    sos = {"kind": "split", "sid": 4625, "symbol": "SOS", "day": "2026-11-19", "ratio": 0.05, "close": 0.15,
           "prev_close": 0.16, "move": 0.047}
    with connect() as conn:
        Q.record_issues(conn, [{"kind": "split_pending", "sid": 4625, "detail": {"fmp_date": "2026-11-19"}},
                               {"kind": "new_security", "sid": 9, "detail": {"symbol": "NEWCO"}}])
        Q.record_checks(conn, date(2026, 11, 24), [Q.CheckResult("splits.consistent", "block", False, "blocked", (sos,))])
    with connect() as conn:
        b = Q.blocked(conn)
    [item] = b["checks"][0]["items"]
    assert [x["kind"] for x in item["issues"]] == ["split_pending"]
    assert "split_pending" in Q.describe_blocked(b)
