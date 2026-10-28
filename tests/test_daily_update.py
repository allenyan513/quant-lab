"""The daily update (qf/data/update.py, backup.staged) and the price-spike
reviews (qf/data/spikes.py), on small made-up tables: no FMP."""

import ast
import inspect
from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from qf.data import backup, spikes
from qf.data import update as U
from qf.data.context import Data
from qf.data.store import DataStore


def no_reviews():
    r = pd.DataFrame(columns=["sid", "ticker", "date", "verdict", "reason"])
    r["date"] = pd.to_datetime(r["date"])
    return r


def series(sid, closes, start="2026-10-19"):
    days = pd.bdate_range(start, periods=len(closes))
    c = pd.Series(closes, index=days, dtype=float)
    return pd.DataFrame({"sid": sid, "date": days, "ticker": sid, "adj_close": c.to_numpy(),
                         "ret": c.pct_change().to_numpy()})


# MSGK on 2026-10-22..27: 389.48, 388.63, 164.03, 305.42 (the first daily update)
MSGK = series("MSGK", [400, 413.41, 412.37, 389.48, 388.63, 164.03, 305.42])
CRASH = series("CRASH", [50, 50, 50, 20, 19, 19.5, 19])          # fell and stayed down: real-looking


def test_a_jump_that_comes_straight_back_is_flagged_and_a_crash_is_not():
    s = spikes.suspects(pd.concat([MSGK, CRASH]), since="2026-10-19", rev=no_reviews())
    assert list(s["ticker"]) == ["MSGK"] and s["date"].iloc[0] == pd.Timestamp("2026-10-26")
    assert s["before"].iloc[0] == pytest.approx(388.63) and s["next_ret"].iloc[0] > 0.8
    assert s["after"].iloc[0] == pytest.approx(305.42)
    assert "MSGK" in spikes.describe(s, "2026-10-19")


def test_a_verdict_silences_the_flag_and_wrong_blanks_the_print():
    rev = pd.DataFrame({"sid": ["MSGK"], "ticker": ["MSGK"], "date": [pd.Timestamp("2026-10-26")],
                        "verdict": ["wrong"], "reason": ["bad print"]})
    assert spikes.suspects(MSGK, rev=rev).empty
    c = spikes.clean(MSGK, rev).set_index("date")
    assert np.isnan(c.at[pd.Timestamp("2026-10-26"), "adj_close"])
    assert c.loc["2026-10-26":, "ret"].isna().all()                      # into and out of the bad close
    assert c.at[pd.Timestamp("2026-10-23"), "ret"] == pytest.approx(388.63 / 389.48 - 1)
    real = rev.assign(verdict="real")
    assert spikes.suspects(MSGK, rev=real).empty and spikes.clean(MSGK, real).equals(MSGK)


def test_a_price_verdict_is_written_as_a_person_would(tmp_path):
    f = tmp_path / "price_reviews.csv"
    f.write_text(spikes.REVIEWS.read_text() + "B,BB,2026-09-01,wrong,x\nZ,ZZ,2026-11-02,wrong,x\n"
                                              "A,AA,2026-10-01,real,x\n")
    before = f.read_text().splitlines()
    line = spikes.add("MSGK", "MSGK", "2026-10-26", "wrong", "wrong;  IBKR closed near 384,\n no news", f)
    assert line == 'MSGK,MSGK,2026-10-26,wrong,"wrong; IBKR closed near 384, no news"\n'
    after = f.read_text().splitlines()
    assert [x for x in after if x != line.strip()] == before                 # nothing else moved, comments kept
    rows = [x.split(",")[1] for x in after if not x.startswith(("#", "sid,"))]
    assert rows == ["BB", "MSGK", "ZZ", "AA"]                                # wrong by date, then real
    assert spikes.add("C", "CC", "2026-10-01T00:00", "wrong", "x", f) == "C,CC,2026-10-01,wrong,x\n"
    rows = [x.split(",")[1] for x in f.read_text().splitlines() if not x.startswith(("#", "sid,"))]
    assert rows == ["BB", "CC", "MSGK", "ZZ", "AA"]                          # a wrong goes above every real
    r = spikes.reviews(f)
    assert len(r) == 5 and set(r["verdict"]) == {"wrong", "real"}
    with pytest.raises(ValueError, match="already has a wrong verdict"):
        spikes.add("MSGK", "MSGK", pd.Timestamp("2026-10-26"), "real", "x", f)
    spikes.add("MSGK", "MSGK", "2026-10-27", "real", "x", f)                 # the next day is another verdict
    with pytest.raises(ValueError, match="reason"):
        spikes.add("X", "X", "2026-10-26", "real", "  \n", f)
    with pytest.raises(ValueError, match="'wrong' or 'real'"):
        spikes.add("X", "X", "2026-10-26", "maybe", "x", f)
    assert len(spikes.reviews(f)) == 6                                       # the refused ones wrote nothing


def test_the_qf_universe_loads_prices_with_the_verdicts(tmp_path, monkeypatch):
    f = tmp_path / "price_reviews.csv"
    f.write_text("sid,ticker,date,verdict,reason\nMSGK,MSGK,2026-10-26,wrong,bad print\n")
    monkeypatch.setattr(spikes, "REVIEWS", f)
    store = DataStore(tmp_path / "qf")
    store.write("prices_daily", MSGK.assign(adj_open=MSGK["adj_close"], adj_high=MSGK["adj_close"],
                                            adj_low=MSGK["adj_close"], volume=1e6))
    qf_ = Data(store).table("prices_daily").set_index("date")
    p6 = Data(store, universe="p6").table("prices_daily").set_index("date")
    assert np.isnan(qf_.at[pd.Timestamp("2026-10-26"), "adj_close"])
    assert p6.at[pd.Timestamp("2026-10-26"), "adj_close"] == pytest.approx(164.03)       # p6 untouched


class Prices:
    """historical-price-eod/dividend-adjusted from a dict: ticker -> [dates]."""

    def __init__(self, trading):
        self.trading, self.asked = trading, []

    def get_many(self, endpoint, params):
        self.asked += [p["symbol"] for p in params]
        return [[{"date": d} for d in self.trading.get(p["symbol"], []) if p["from"] <= d <= p["to"]]
                for p in params]


def test_a_second_share_class_is_not_taken_for_a_ticker_change():
    todo = pd.DataFrame({"sid": ["ALPHABET", "SPHERE", "NEWCO"], "ticker": ["GOOG", "DRK", "NEW"],
                         "is_new": [False, False, True]})
    before = pd.Series({"ALPHABET": "GOOGL", "SPHERE": "ANY"})
    fmp = Prices({"GOOGL": ["2026-10-26", "2026-10-27"], "ANY": ["2026-09-30"]})      # ANY stopped trading
    fixed, kept = U.confirm_renames(fmp, todo, before, pd.Timestamp("2026-09-30"), pd.Timestamp("2026-10-27"))
    assert kept == ["ALPHABET"] and sorted(fmp.asked) == ["ANY", "GOOGL"]
    assert list(fixed["ticker"]) == ["GOOGL", "DRK", "NEW"]


def test_overdue_statements_wait_for_the_weekly_sweep():
    todo = pd.DataFrame({"sid": ["LATE", "FRESH"]})
    st = pd.DataFrame({"sid": ["LATE", "FRESH"], "kind": "quarter",
                       "period_end": pd.to_datetime(["2026-03-31", "2026-06-30"]),
                       "known": pd.to_datetime(["2026-05-01", "2026-08-01"])})
    e = pd.DataFrame({"sid": ["FRESH"], "announced": pd.to_datetime(["2026-10-21"])})
    day = pd.Timestamp("2026-10-27")
    q, _ = U.statement_candidates(todo, st, e, day)
    assert list(q) == ["LATE", "FRESH"]
    q, _ = U.statement_candidates(todo, st, e, day, ask_overdue=False)
    assert list(q) == ["FRESH"]                                          # announced: still asked


def test_the_heal_window_replaces_a_corrected_close():
    old = series("X", [10, 11, 12, 30, 13])                              # 30 = a close FMP later fixed
    new = series("X", [12, 12.5, 13, 13.2], start="2026-10-21")         # fetched again from the heal day
    merged, rescaled = U.merge_prices(old.copy(), new, pd.Timestamp("2026-10-21"))
    m = merged.set_index("date")["adj_close"]
    assert rescaled == 0 and m[pd.Timestamp("2026-10-22")] == 12.5 and m[pd.Timestamp("2026-10-26")] == 13.2
    assert m[pd.Timestamp("2026-10-19")] == 10


def test_the_update_is_final_after_six_pm_eastern():
    assert U.final_day(datetime(2026, 10, 27, 17, 59, tzinfo=U.ET)) == pd.Timestamp("2026-10-26")
    assert U.final_day(datetime(2026, 10, 27, 18, 0, tzinfo=U.ET)) == pd.Timestamp("2026-10-27")


def test_a_staged_update_swaps_in_whole_or_not_at_all(tmp_path):
    store = DataStore(tmp_path / "qf")
    store.write("calendar", pd.DataFrame({"date": pd.bdate_range("2026-10-01", periods=3)}))
    before = store.version()
    with pytest.raises(RuntimeError):
        with backup.staged(store) as s:
            s.write("calendar", pd.DataFrame({"date": pd.bdate_range("2026-10-01", periods=4)}))
            raise RuntimeError("the update died half-way")
    assert store.version() == before and len(store.read("calendar")) == 3
    with backup.staged(store) as s:
        s.write("calendar", pd.DataFrame({"date": pd.bdate_range("2026-10-01", periods=4)}))
        assert len(store.read("calendar")) == 3                          # nobody sees it before the swap
    assert len(store.read("calendar")) == 4
    assert sorted(p.name for p in tmp_path.iterdir()) == ["qf"]          # no staging or previous copy left


def test_the_web_follows_a_new_store_but_not_under_a_running_job(tmp_path):
    from fastapi.testclient import TestClient

    from qf.api.app import create_app
    store = DataStore(tmp_path / "qf")
    store.write("calendar", pd.DataFrame({"date": pd.bdate_range("2026-10-01", periods=3)}))
    app = create_app(data=Data(store), web_dist=None, ledger_root=tmp_path / "ledger", ib_root=tmp_path / "ib",
                     reload_data=True)
    c = TestClient(app)
    first = app.state.data
    store.write("calendar", pd.DataFrame({"date": pd.bdate_range("2026-10-01", periods=4)}))
    app.state.jobs.busy = lambda: True
    c.get("/api/jobs")
    assert app.state.data is first                                       # the job keeps its Data
    app.state.jobs.busy = lambda: False
    c.get("/api/jobs")
    assert app.state.data is not first and app.state.store_version == store.version()
    assert len(app.state.data.calendar) == 4


def rets(sid, r1, r2):
    """Three sessions whose returns are given directly (no float from closes)."""
    days = pd.bdate_range("2026-10-21", periods=3)
    return pd.DataFrame({"sid": sid, "date": days, "ticker": sid, "adj_close": [100.0, 100 * (1 + r1), 100.0],
                         "ret": [np.nan, r1, r2]})


@pytest.mark.parametrize("r1, r2, flagged", [
    (0.40, -0.40, True),                                     # exactly SPIKE in size
    (0.399, -0.40, False),                                   # just under it
    (-0.40, 0.40, True),                                     # down then up
    (0.50, np.expm1(-0.51 * np.log1p(0.50)), True),          # takes back 51% of the move (log terms)
    (0.50, np.expm1(-0.49 * np.log1p(0.50)), False),         # 49%: not enough
    (-0.50, -0.40, False),                                   # kept falling: same sign, however big
])
def test_the_spike_thresholds(r1, r2, flagged):
    s = spikes.suspects(rets("X", r1, r2), rev=no_reviews())
    assert (len(s) == 1) == flagged, s


def test_labels_use_complete_months_only(tmp_path):
    """test_engine's world runs Jan 25 - Feb 5 2024: January is complete (its
    last weekday, the 31st, is in the data), February is not - its 3 days
    are not "February's return" (found when the store first ended on Oct 27)."""
    from qf.research import labels
    from test_engine import world
    r = labels.monthly_returns(world(tmp_path))
    assert list(r.index) == [pd.Period("2024-01", "M")]                 # before the fix: January and February
    assert r.loc[pd.Period("2024-01", "M")].isna().all()                 # every company's first month: no start close


def test_with_the_monthly_panel_only_companies_of_a_billion_or_more_are_flagged():
    both = pd.concat([MSGK, series("PENNY", [1, 1, 1, 1, 1, 0.4, 0.9])])            # the same shape at $50M
    panel = pd.DataFrame({"sid": ["MSGK", "PENNY"], "month": pd.Period("2026-09", "M"), "mcap": [9.8e9, 50e6]})
    s = spikes.suspects(both, since="2026-10-19", rev=no_reviews(), monthly=panel)
    assert list(s["ticker"]) == ["MSGK"]
    edge = panel.assign(mcap=[1e9, 999e6])                                          # exactly $1B counts
    assert list(spikes.suspects(both, rev=no_reviews(), monthly=edge)["ticker"]) == ["MSGK"]
    assert len(spikes.suspects(both, rev=no_reviews())) == 2                         # no panel: any size


def test_no_function_in_the_updater_rebinds_a_module_it_imports():
    """update() once named its market caps `caps`, hiding the caps module: the
    month-end step's caps.suspects() would have raised after ~2 h of fetching."""
    tree = ast.parse(inspect.getsource(U))
    imported = {a.asname or a.name.split(".")[0] for n in tree.body if isinstance(n, (ast.Import, ast.ImportFrom))
                for a in n.names}
    bad = [(f.name, t.id, t.lineno) for f in ast.walk(tree) if isinstance(f, ast.FunctionDef)
           for t in ast.walk(f) if isinstance(t, ast.Name) and isinstance(t.ctx, ast.Store) and t.id in imported]
    assert {"caps", "pd", "np"} <= imported
    assert bad == []


def test_the_update_log_names_where_each_size_tier_ends():
    # 3,001 eligible companies at $300.1B, $300.0B, ... $0.1B: rank r has (3002 - r) * $100M,
    # so #500 = $250.2B, #1,500 = $150.2B, #3,000 = $0.2B (one rank off would print .1 / .3).
    # An ineligible $1T company ranks nowhere (counted, it would shift each edge by one rank).
    rows = pd.DataFrame({"mcap": np.arange(3001, 0, -1) * 1e8, "eligible": True})
    rows = pd.concat([rows, pd.DataFrame({"mcap": [1e12], "eligible": [False]})], ignore_index=True)
    assert U.tier_edges(rows) == "size tiers end at large #500 $250.2B, mid #1,500 $150.2B, small #3,000 $0.2B"
    # Only 600 eligible ($60.0B down to $0.1B): #500 = (601 - 500) * $100M = $10.1B; mid and small not filled.
    assert U.tier_edges(rows.tail(601)) == "size tiers end at large #500 $10.1B, mid #1,500 -, small #3,000 -"
