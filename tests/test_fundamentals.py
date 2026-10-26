"""Fundamentals: each rule on made-up statements, then parity with P6."""

import numpy as np
import pandas as pd
import pytest

from qf import Calendar
from qf.data import fundamentals as F
from qf.data.update import statement_candidates

CAL = Calendar(pd.bdate_range("2023-01-02", "2025-12-31"))


def q(sid, end, accepted, ni, assets=100.0, kind="quarter"):
    row = {f: np.nan for f in F.FIELDS}
    row.update({"sid": sid, "kind": kind, "period_end": pd.Timestamp(end), "known_at": pd.Timestamp(accepted),
                "netIncome": ni, "totalAssets": assets, "ticker": sid})
    return row


def frame(rows):
    return F.clean_statements(pd.DataFrame(rows), CAL)


def months(sid, *ends):
    e = pd.DatetimeIndex([CAL.on_or_before(x) for x in ends])
    return pd.DataFrame({"sid": sid, "month": e.to_period("M"), "month_end": e})


def test_known_waits_for_the_last_statement_and_the_close():
    answers = {"income-statement": [{"date": "2024-03-31", "acceptedDate": "2024-05-01 09:00:00", "netIncome": 5}],
               "balance-sheet-statement": [{"date": "2024-03-31", "acceptedDate": "2024-05-02 17:30:00",
                                            "totalAssets": 50}]}
    s = F.clean_statements(F.statements_from_fmp("A", "A", "quarter", answers), CAL)
    assert s.loc[0, "known_at"] == pd.Timestamp("2024-05-02 17:30:00")      # the later of the two
    assert s.loc[0, "known"] == pd.Timestamp("2024-05-03")                  # after 16:00 -> next session


def test_placeholder_acceptance_gets_the_sec_deadline():
    s = frame([q("A", "2024-03-31", "2024-03-31", 1.0), q("A", "2024-12-31", "2024-12-31", 1.0, kind="annual")])
    by = s.set_index("kind")
    assert by.loc["quarter", "known_at"] == pd.Timestamp("2024-05-15")       # +45 days
    assert by.loc["annual", "known_at"] == pd.Timestamp("2025-03-31")        # +90 days
    assert by["known_imputed"].all()


def test_ttm_needs_four_consecutive_quarters():
    rows = [q("A", e, pd.Timestamp(e) + pd.Timedelta(days=30), 1.0)
            for e in ["2023-03-31", "2023-06-30", "2023-09-30", "2023-12-31", "2024-06-30"]]
    t = F.ttm(frame(rows)).set_index("period_end")["netIncome"]
    assert t["2023-12-31"] == 4.0
    assert np.isnan(t["2024-06-30"])                                          # Q1 2024 missing: not in a row


def test_near_duplicate_periods_merge_field_by_field():
    a = q("A", "2024-01-31", "2024-03-28", 39.0, assets=np.nan, kind="annual")
    b = q("A", "2024-02-01", "2024-03-29", np.nan, assets=500.0, kind="annual")
    d = F.dedupe_periods(frame([a, b]))
    assert len(d) == 1
    row = d.iloc[0]
    assert row["netIncome"] == 39.0 and row["totalAssets"] == 500.0
    assert row["known"] == pd.Timestamp("2024-03-29")                         # the later one: safe side
    assert row["period_end"] == pd.Timestamp("2024-02-01")


def test_newest_period_wins_ties_and_late_amendments():
    # Q4 2023 is accepted a year late; Q1-Q3 2024 then all become 'known'
    # on that day (TTM rule). The newest period must win the tie.
    rows = [q("A", "2023-03-31", "2023-05-01", 1.0), q("A", "2023-06-30", "2023-08-01", 1.0),
            q("A", "2023-09-30", "2023-11-01", 1.0), q("A", "2023-12-31", "2024-12-02", 1.0),
            q("A", "2024-03-31", "2024-05-01", 2.0), q("A", "2024-06-30", "2024-08-01", 3.0),
            q("A", "2024-09-30", "2024-11-01", 4.0)]
    st = frame(rows)
    pit = F.point_in_time(st, months("A", "2024-12-31"))
    assert pit.loc[0, "period_end"] == pd.Timestamp("2024-09-30")
    shuffled = F.point_in_time(st.sample(frac=1, random_state=3), months("A", "2024-12-31"))
    pd.testing.assert_frame_equal(pit, shuffled)                              # row order never matters


def test_stale_annual_does_not_fill_a_blank_ttm():
    rows = [q("A", "2020-12-31", "2021-03-01", -11.0, kind="annual"),
            q("A", "2024-09-30", "2024-11-01", np.nan)]
    pit = F.point_in_time(frame(rows), months("A", "2024-12-31"))
    assert np.isnan(pit.loc[0, "netIncome"])


def test_momentum_compounds_monthly_returns():
    m = pd.DataFrame({"sid": "A", "month": pd.period_range("2024-01", periods=13, freq="M"),
                      "ret": [0.01] * 13, "mcap": 1e9})
    for f in F.FIELDS:
        m[f] = np.nan
    f = F.factors(m)
    assert f["momentum_12_1"].iloc[12] == pytest.approx(1.01 ** 11 - 1)       # months t-11 .. t-1
    assert np.isnan(f["momentum_12_1"].iloc[10])


def test_statement_candidates():
    st = frame([q("A", "2024-06-30", "2024-08-05", 1.0), q("B", "2024-06-30", "2024-08-05", 1.0),
                q("C", "2024-01-31", "2024-03-10", 1.0)])
    e = pd.DataFrame({"sid": ["A", "B"], "announced": pd.to_datetime(["2024-07-25", "2024-10-24"])})
    todo = pd.DataFrame({"sid": ["A", "B", "C"], "ticker": ["A", "B", "C"]})
    need_q, _ = statement_candidates(todo, st, e, pd.Timestamp("2024-10-15"))   # A: 107 days, not overdue
    # A announced BEFORE its stored 10-Q: nothing new; B after it: new quarter;
    # C: nothing announced, but its last quarter is 9 months old: overdue.
    assert list(need_q) == ["B", "C"]


# --- parity with P6 ----------------------------------------------------------
def test_matches_p6(engine_data):
    m = engine_data.table("monthly")
    legacy = engine_data.table("p6_legacy")
    j = m.merge(legacy, on=["sid", "month"], suffixes=("", "_p6"))
    j = j[j["month"] >= pd.Period("2021-01", "M")]
    out = {}
    for f in ["revenue", "netIncome", "totalAssets", "return_on_capital", "earnings_yield", "book_to_market",
              "momentum_12_1"]:
        a, b = j[f].astype(float), j[f"{f}_p6"].astype(float)
        if f in ("earnings_yield", "book_to_market"):            # per dollar of market cap, which the
            a, b = a * j["mcap"], b * j["mcap_p6"]               # 10/26 fix changed (design doc 10e)
        out[f] = ((a.isna() & b.isna()) | np.isclose(a, b, rtol=1e-6)).mean()
    print("\nidentical to P6: " + ", ".join(f"{k} {v:.1%}" for k, v in out.items()))
    assert min(out.values()) > 0.98


def test_a_preferred_is_not_a_ticker_change(tmp_path, monkeypatch):
    """AT&T's baby bond TBB shares AT&T's CIK: while T still trades, TBB
    must not replace it (the September replay's 134-company bug)."""
    from qf import DataStore
    from qf.data import update as U
    store = DataStore(tmp_path)
    store.write("listings", pd.DataFrame({"sid": ["0000732717", "0000000001"], "month": pd.Period("2026-08", "M"),
                                          "month_end": pd.Timestamp("2026-08-31"), "ticker": ["T", "OLD"]}))
    store.write("securities", pd.DataFrame({"sid": ["0000732717", "0000000001"], "ticker": ["T", "OLD"],
                                            "sector": "x", "industry": "x", "exchange": "NYSE"}))
    scr = pd.DataFrame({"symbol": ["T", "TBB", "NEW"], "avgVolume": [1e7, 1e4, 1e5],
                        "sector": "x", "industry": "x"})
    prof = {"TBB": [{"cik": "0000732717"}], "NEW": [{"cik": "0000000001"}]}

    class Fake:
        def get(self, ep, **kw):
            return scr.to_dict("records") if ep == "company-screener" else prof.get(kw.get("symbol"))
        def get_many(self, ep, params, **kw):
            return [prof.get(p["symbol"]) for p in params]

    monkeypatch.setattr(U, "EXCHANGES", ["NYSE"])
    todo, _, new = U.companies(store, Fake(), pd.Period("2026-08", "M"))
    t = todo.set_index("sid")["ticker"]
    assert t["0000732717"] == "T"            # TBB skipped: T still trades
    assert t["0000000001"] == "NEW"          # OLD is gone: a real ticker change
    assert new.empty
