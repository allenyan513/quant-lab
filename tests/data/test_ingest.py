"""Pure functions in the ingest code: the cleaning rules are all here, tested with hand-written samples. Sample structure follows the real FMP responses; the numbers are made up."""
from datetime import date, datetime

import numpy as np
import pandas as pd
import pytest

from quantlab.data.ingest import current_symbols, prices, securities, statements
from quantlab.data.providers.fmp import parse
from quantlab.data.quality import blocking_failures, run_checks
from quantlab.data.schemas import TABLES
from quantlab.data.store import Store
from quantlab.testing import cases as K


def ts(d):
    return pd.Timestamp(d)


# -- Securities --

@pytest.mark.parametrize("symbol, name, etf, fund, adr, expected", [
    ("AAPL", "Apple Inc.", False, False, False, ("common", False, None)),
    ("SPY", "SPDR S&P 500 ETF Trust", True, False, False, ("etf", False, None)),
    ("VFIAX", "Vanguard 500 Index Fund", False, True, False, ("fund", False, None)),
    ("BRK-B", "Berkshire Hathaway Inc.", False, False, False, ("common", False, "B")),
    ("GOOG", "Alphabet Inc. Class C Capital Stock", False, False, False, ("common", False, "C")),
    ("BAC-PB", "Bank of America Corporation", False, False, False, ("preferred", False, None)),
    ("TRTN-PA", "Triton International Limited", False, False, False, ("preferred", False, None)),
    ("XYZ", "XYZ Corp 6.5% Senior Notes due 2030", False, False, False, ("preferred", False, None)),
    ("PFBC", "Preferred Bank", False, False, False, ("common", False, None)),               # a normal company with Preferred in its name
    ("KCAC-UN", "Kensington Capital Acquisition Corp. Units", False, False, False, ("other", False, None)),
    ("MTAL-WT", "Metals Acquisition Corp Warrants", False, False, False, ("other", False, None)),
    ("LOVIU", "Live Oak Acquisition Corp. VI Units", False, False, False, ("other", False, None)),
    ("ABCDW", "ABCD Holdings Warrant", False, False, False, ("other", False, None)),
    ("ABCDR", "ABCD Holdings Rights", False, False, False, ("other", False, None)),
    ("AACQU", "Artius Acquisition Inc.", False, False, False, ("other", False, None)),      # Units is not in the name, so go by the fifth letter
    ("CHKEW", "Chesapeake Energy Corporation", False, False, False, ("other", False, None)),
    ("AEBIV", "Aebi Schmidt Holding AG Common Stock When-Issued", False, False, False, ("other", False, None)),
    ("GAINL", "Gladstone Investment Corporation", False, False, False, ("other", False, None)),   # notes
    ("AVGOP", "Broadcom Inc.", False, False, False, ("preferred", False, None)),
    ("FITBO", "Fifth Third Bancorp", False, False, False, ("preferred", False, None)),
    ("GOOGL", "Alphabet Inc.", False, False, False, ("common", False, None)),               # a common stock ending in L, an exception
    ("LBRDK", "Liberty Broadband Corporation", False, False, False, ("common", False, None)),    # K, A, B are share classes
    ("DISCA", "Warner Bros. Discovery, Inc.", False, False, False, ("common", False, None)),
    ("GSTCQ", "Gastar Exploration Inc.", False, False, False, ("common", False, None)),         # Q: in bankruptcy, still a common stock
    ("UNTC", "Unit Corporation", False, False, False, ("common", False, None)),             # the company is simply called Unit
    ("TSM", "Taiwan Semiconductor Manufacturing Company Limited", False, False, True, ("common", True, None)),
    ("ARM", "Arm Holdings plc American Depositary Shares", False, False, False, ("common", True, None)),   # not flagged in the profile, but in the name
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
                                          date(2026, 11, 18), date(2010, 6, 1)]      # a missing or future listing date: use today
    assert (sec["known_date"] == sec["first_date"]).all() and (sym["start_date"] == sec["first_date"]).all()
    TABLES["securities"].arrow(sec)
    TABLES["symbols"].arrow(sym)


def test_listing_date_moves_to_a_session():
    p = profiles([("AAA", "A", "NYSE", None, False, False, False, "2024-07-04")])      # listed on a holiday: moved to the next day
    sec, _ = securities.new_rows(p, 1, date(2026, 11, 18))
    assert sec["first_date"].iloc[0] == date(2024, 7, 5)


def test_match_renames():
    current = pd.Series({"OLDN": 9, "AAA": 3, "KEEP": 5})
    changes = pd.DataFrame({"date": ["2021-06-01", "2021-06-01", "2020-01-01"], "old": ["OLDN", "KEEP", "XXX"],
                            "new": ["NEWN", "KEPT", "AAA2"]})
    listed = {"NEWN", "AAA", "KEEP", "KEPT", "AAA2"}
    got = securities.match_renames(["NEWN", "KEPT", "AAA2"], current, listed, changes)
    assert got == {"NEWN": 9}                 # KEEP is still on the list: not a rename; XXX is not our ticker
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
    assert securities.infer_renames(p, sec, current, listed={"NEW-B", "OLD-A", "OLD-B"}) == {}     # the old ticker is still there: not a rename


def test_set_first_dates_only_moves_earlier():
    sec = pd.DataFrame({"sid": [1, 2], "first_date": pd.to_datetime(["2022-12-30", "2019-01-02"]),
                        "known_date": pd.to_datetime(["2022-12-30", "2019-01-02"])})
    sym = pd.DataFrame({"sid": [1, 1, 2], "start_date": pd.to_datetime(["2022-12-30", "2023-05-01", "2019-01-02"]),
                        "known_date": pd.to_datetime(["2022-12-30", "2023-05-01", "2019-01-02"])})
    first = pd.Series({1: ts("2021-01-04"), 2: ts("2021-01-04")})
    s, y = securities.set_first_dates(sec, sym, first)
    assert s["sid"].tolist() == [1] and s["first_date"].iloc[0] == ts("2021-01-04")      # sid 2 has an earlier listing date: left as is
    assert y["start_date"].tolist() == [ts("2021-01-04"), ts("2023-05-01"), ts("2019-01-02")]     # only the first ticker row changes


def test_tracked_leaves_out_adrs_and_odd_types():
    sec = pd.DataFrame({"sid": [1, 2, 3, 4, 5], "security_type": ["etf", "common", "common", "preferred", "other"],
                        "is_adr": [False, False, True, False, False]})
    assert securities.tracked(sec)["sid"].tolist() == [1, 2]


# -- Prices --

def test_price_rows_read_the_misleading_field_names():
    """The unadjusted endpoint's fields are called adjOpen, adjClose, but hold raw prices."""
    raw = [{"symbol": "AAA", "date": "2024-01-03", "adjOpen": 10.5, "adjHigh": 11, "adjLow": 10, "adjClose": 10.8, "volume": 1000},
           {"symbol": "AAA", "date": "2024-01-02", "adjOpen": 0, "adjHigh": None, "adjLow": 9.5, "adjClose": 10.0, "volume": -5},
           {"symbol": "AAA", "date": "2024-01-02", "adjOpen": 1, "adjHigh": 1, "adjLow": 1, "adjClose": 1.0, "volume": 1},
           {"symbol": "AAA", "date": "2024-01-04", "adjOpen": 10, "adjHigh": 10, "adjLow": 10, "adjClose": 0, "volume": 10},
           {"symbol": "AAA", "date": "2024-01-05", "adjOpen": 10, "adjHigh": 10, "adjLow": 10, "adjClose": None, "volume": 10}]
    got = parse.price_rows(7, raw)
    assert got["date"].tolist() == [ts("2024-01-02"), ts("2024-01-03")]            # ascending; for a repeated date keep the first; rows without a close are dropped
    assert got.iloc[0][["open", "high", "low", "close", "volume"]].tolist() == [10.0, 10.0, 9.5, 10.0, 0.0]   # missing ones are filled with the close
    assert got.iloc[1]["close"] == 10.8 and (got["sid"] == 7).all() and (got["known_date"] == got["date"]).all()
    TABLES["prices_daily"].arrow(got)
    assert parse.price_rows(7, []).empty


def test_restated_counts_changed_closes():
    old = pd.DataFrame({"sid": [1, 1, 2], "date": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-03"]), "close": [10.0, 11.0, 5.0]})
    new = old.assign(close=[10.0, 11.5, 5.0])
    assert prices.restated(old, new) == 1 and prices.restated(old, old) == 0 and prices.restated(old.iloc[:0], new) == 0


def test_split_rows():
    raw = [{"symbol": "A", "date": "2020-08-31", "numerator": 4, "denominator": 1},
           {"symbol": "A", "date": "2021-03-01", "numerator": 1, "denominator": 10},
           {"symbol": "A", "date": "2022-01-03", "numerator": 1, "denominator": 1},        # 1:1 is not a split
           {"symbol": "A", "date": "2022-02-01", "numerator": 3, "denominator": 0},        # denominator is 0: dropped
           {"symbol": "A", "date": None, "numerator": 2, "denominator": 1}]
    got = parse.split_rows(3, raw)
    assert got["ratio"].tolist() == [4.0, 0.1] and (got["known_date"] == got["date"]).all()
    TABLES["splits"].arrow(got)


def test_dividend_rows_use_the_raw_amount_and_add_same_day_payments():
    raw = [{"symbol": "A", "date": "2020-08-07", "dividend": 0.82, "adjDividend": 0.205},
           {"symbol": "A", "date": "2020-08-07", "dividend": 0.10, "adjDividend": 0.025},
           {"symbol": "A", "date": "2020-05-08", "dividend": 0, "adjDividend": 0}]
    got = parse.dividend_rows(3, raw)
    assert got["ex_date"].tolist() == [ts("2020-08-07")] and got["amount"].iloc[0] == pytest.approx(0.92)
    TABLES["dividends"].arrow(got)


def test_cap_rows_use_fmp_when_given_and_carry_shares_otherwise():
    px = pd.DataFrame({"sid": 1, "date": pd.to_datetime(["2024-01-02", "2024-01-03", "2024-01-04", "2024-01-05"]),
                       "close": [100.0, 110.0, 30.0, 31.0]})
    caps = pd.DataFrame({"sid": [1], "date": pd.to_datetime(["2024-01-02"]), "market_cap": [1000.0]})
    splits = pd.DataFrame({"sid": [1], "date": pd.to_datetime(["2024-01-04"]), "ratio": [4.0]})
    none = pd.DataFrame(columns=["sid", "date", "shares"])
    got = prices.cap_rows(caps, px, splits, none).set_index("date")
    assert got["shares"].tolist() == [10.0, 10.0, 40.0, 40.0]                      # shares are multiplied by 4 from the split day
    assert got["market_cap"].tolist() == [1000.0, 1100.0, 1200.0, 1240.0]          # days without a given market cap: shares x close
    TABLES["market_cap"].arrow(got.reset_index())


def _filings(shares, known):
    return pd.DataFrame({"sid": 1, "freq": "Q", "period_end": pd.to_datetime(known) - pd.Timedelta(days=30), "version": 1,
                         "known_date": pd.to_datetime(known), "shares_diluted": shares})


def test_statement_shares_restated_for_a_later_split_are_not_split_again():
    """FMP restates old filings to the shares after a later split; carrying them through the split again made the
    caps before it 10x too large (NFLX $4.3T)."""
    px = pd.DataFrame({"sid": 1, "date": pd.to_datetime(["2025-11-14", "2025-11-17", "2026-02-02"]),
                       "close": [1000.0, 100.0, 100.0]})
    splits = pd.DataFrame({"sid": [1], "date": pd.to_datetime(["2025-11-17"]), "ratio": [10.0]})
    no_caps = pd.DataFrame(columns=["sid", "date", "market_cap"])
    known = ["2025-04-20", "2025-10-20", "2026-01-25"]
    restated = prices.statement_shares(_filings([4.4e9, 4.3e9, 4.3e9], known), splits)
    as_reported = prices.statement_shares(_filings([4.4e8, 4.3e8, 4.3e9], known), splits)
    for seed in (restated, as_reported):
        assert seed["shares"].tolist() == pytest.approx([4.4e8, 4.3e8, 4.3e9])       # each on its own day's basis
        caps = prices.cap_rows(no_caps, px, splits, seed)["market_cap"].tolist()
        assert caps == pytest.approx([4.3e11, 4.3e11, 4.3e11])
    # no filing after the split yet: can't be told, taken as reported (and without splits: as before)
    early = _filings([4.4e9, 4.3e9], known[:2])
    assert prices.statement_shares(early, splits)["shares"].tolist() == [4.4e9, 4.3e9]
    assert prices.statement_shares(early)["shares"].tolist() == [4.4e9, 4.3e9]


def test_cap_rows_start_from_the_last_known_shares():
    px = pd.DataFrame({"sid": [1, 1, 2], "date": pd.to_datetime(["2024-01-03", "2024-01-04", "2024-01-03"]), "close": [10.0, 4.0, 7.0]})
    known = pd.DataFrame({"sid": [1], "date": pd.to_datetime(["2024-01-02"]), "shares": [100.0]})
    splits = pd.DataFrame({"sid": [1, 1], "date": pd.to_datetime(["2023-06-01", "2024-01-04"]), "ratio": [2.0, 3.0]})
    got = prices.cap_rows(pd.DataFrame(columns=["sid", "date", "market_cap"]), px, splits, known)
    assert got["sid"].tolist() == [1, 1]                                           # sid 2 has neither market cap nor known shares: no output
    assert got["shares"].tolist() == [100.0, 300.0]                                # splits before the known share count are not applied again
    assert got["market_cap"].tolist() == [1000.0, 1200.0]
    assert prices.cap_rows(known.rename(columns={"shares": "market_cap"}), px.iloc[:0], splits, known).empty


# -- Statements --

def stmt(period, accepted, **values):
    return {"date": period, "symbol": "AAA", "reportedCurrency": "USD", "acceptedDate": accepted, "fiscalYear": period[:4],
            "period": "Q1", **values}


def three(period, accepted, revenue=100.0, net=10.0):
    return ([stmt(period, accepted, revenue=revenue, netIncome=net, operatingIncome=20.0)],
            [stmt(period, accepted, totalAssets=500.0, totalDebt=50.0, totalStockholdersEquity=200.0)],
            [stmt(period, accepted, netCashProvidedByOperatingActivities=30.0, capitalExpenditure=-5.0)])


@pytest.mark.parametrize("accepted, known", [
    ("2024-05-02 08:05:15", "2024-05-02"),      # before the open: same day
    ("2024-05-02 15:59:59", "2024-05-02"),      # before the close: same day
    ("2024-05-02 16:00:00", "2024-05-03"),      # 16:00 and later: the next trading day
    ("2024-05-03 18:30:00", "2024-05-06"),      # after the close on Friday: Monday
    ("2024-05-04 10:00:00", "2024-05-06"),      # Saturday: Monday
    ("2024-07-03 16:30:00", "2024-07-05"),      # after the close the day before a holiday: after the holiday
])
def test_known_date_follows_the_acceptance_time(accepted, known):
    got = parse.statement_rows(7, "Q", *three("2024-03-31", accepted))
    assert got["known_date"].iloc[0] == ts(known) and not got["known_imputed"].iloc[0]
    assert statements.known_session(datetime.fromisoformat(accepted)) == date.fromisoformat(known)


def test_transform_maps_fields_and_takes_the_latest_acceptance():
    i, b, c = three("2024-03-31", "2024-05-02 08:00:00")
    b[0]["acceptedDate"] = "2024-05-08 17:00:00"                                   # the balance sheet arrived late: the latest one wins
    got = parse.statement_rows(7, "Q", i, b, c)
    row = got.iloc[0]
    assert (row["sid"], row["freq"], row["version"], row["fiscal_year"], row["fiscal_period"], row["currency"]) == \
           (7, "Q", 1, 2024, "Q1", "USD")
    assert (row["revenue"], row["net_income"], row["total_debt"], row["total_equity"], row["cfo"], row["capex"]) == \
           (100.0, 10.0, 50.0, 200.0, 30.0, -5.0)
    assert np.isnan(row["gross_profit"])                                           # a line item FMP did not give: empty
    assert row["accepted_at"] == ts("2024-05-08 17:00:00") and row["known_date"] == ts("2024-05-09")
    TABLES["statements"].arrow(got)


@pytest.mark.parametrize("freq, accepted, days", [("Q", "2024-03-31 00:00:00", 45), ("A", "2024-04-05 06:00:00", 90),
                                                   ("Q", None, 45)])
def test_placeholder_acceptance_is_imputed(freq, accepted, days):
    got = parse.statement_rows(7, freq, *three("2024-03-31", accepted))
    assert got["known_imputed"].iloc[0]
    assert got["accepted_at"].iloc[0] == ts("2024-03-31") + pd.Timedelta(days=days)
    assert got["known_date"].iloc[0] >= got["accepted_at"].iloc[0].normalize()


def test_transform_needs_all_three_statements():
    i, b, c = three("2024-03-31", "2024-05-02 08:00:00")
    assert parse.statement_rows(7, "Q", i, b, []).empty
    c[0]["date"] = "2023-12-31"                                                    # the cash flow statement is for a different period: does not match
    assert parse.statement_rows(7, "Q", i, b, c).empty
    two = parse.statement_rows(7, "Q", i + three("2023-12-31", "2024-02-01 08:00:00")[0],
                               b + three("2023-12-31", "2024-02-01 08:00:00")[1],
                               c[:0] + three("2024-03-31", "2024-05-02 08:00:00")[2])
    assert two["period_end"].tolist() == [ts("2024-03-31")]


def test_merge_versions():
    old = parse.statement_rows(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00"))
    same = parse.statement_rows(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00"))
    assert statements.merge_versions(old, same, date(2024, 6, 3)).empty            # unchanged: not written

    tiny = parse.statement_rows(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00", net=10.0 + 1e-9))
    assert statements.merge_versions(old, tiny, date(2024, 6, 3)).empty            # within tolerance: not a change

    changed = parse.statement_rows(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00", net=8.0))
    add = statements.merge_versions(old, changed, date(2024, 6, 3))
    assert add["version"].tolist() == [2] and add["net_income"].iloc[0] == 8.0
    assert add["known_date"].iloc[0] == ts("2024-06-03")                           # the day the change was found
    assert add["accepted_at"].iloc[0] == ts("2024-02-01 08:00:00")

    both = pd.concat([old, add])
    again = statements.merge_versions(both, changed, date(2024, 6, 4))
    assert again.empty                                                             # compared with the latest version, not with the first
    third = statements.merge_versions(both, same, date(2024, 6, 5))
    assert third["version"].tolist() == [3]                                        # changed back again: also a change

    new_period = parse.statement_rows(7, "Q", *three("2024-03-31", "2024-05-02 08:00:00"))
    add = statements.merge_versions(old, pd.concat([same, new_period]), date(2024, 6, 3))
    assert add["period_end"].tolist() == [ts("2024-03-31")] and add["version"].tolist() == [1]
    assert add["known_date"].iloc[0] == ts("2024-05-02")                           # a new period: the day computed from the received time

    filled = parse.statement_rows(7, "Q", *three("2023-12-31", "2024-02-01 08:00:00"))
    filled["gross_profit"] = 40.0                                                  # it was empty and now has a value: counts as a change
    assert statements.merge_versions(old, filled, date(2024, 6, 3))["version"].tolist() == [2]
    assert len(statements.merge_versions(old.iloc[:0], same, date(2024, 6, 3))) == 1


def test_overdue():
    have = pd.DataFrame({"sid": [1, 1, 2], "freq": ["Q", "Q", "Q"],
                         "period_end": pd.to_datetime(["2024-03-31", "2024-06-30", "2024-03-31"])})
    assert statements.overdue(have, [1, 2, 3], date(2024, 9, 1)) == [2, 3]         # the latest period of sid 2 is over 100 days old; sid 3 has none


# -- Checks --

def test_checks_pass_on_good_data(store):
    checks = run_checks(store, date(2024, 12, 31), failed=1, tracked=80)
    assert [c.name for c in checks] == ["calendar.matches_exchange", "prices.has_day", "prices.coverage",
                                        "prices.fetch_failures", "keys.unique", "known.not_null", "splits.consistent",
                                        "caps.coverage", "rows.jump", "prices.restated", "statements.fresh",
                                        "fx.coverage", "fx.jumps", "caps.suspects", "prices.suspects", "dividends.suspects",
                                        "ff.fresh"]
    assert all(c.ok for c in checks) and not blocking_failures(checks)
    assert "1,510 trading days" in checks[0].detail and "83" in checks[2].detail


def test_split_check_sees_the_recent_split(store):
    checks = {c.name: c for c in run_checks(store, date(2022, 6, 3))}
    assert checks["splits.consistent"].ok and "Splits in the last 10 days: 1," in checks["splits.consistent"].detail


def broken(store, tmp_path, table, change):
    """Break one table of the fake data and get a new Store."""
    import shutil
    root = tmp_path / "broken"
    shutil.copytree(store.root, root)
    s = Store(root)
    txn = s.begin("break it")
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
    checks = run_checks(wrong_split, date(2022, 6, 3))
    split = {c.name: c for c in checks}["splits.consistent"]
    assert [c.name for c in blocking_failures(checks)] == ["splits.consistent"]   # stops the update until judged
    assert not split.ok and str(K.SPLIT_4_FOR_1) in split.detail
    warn = [c for c in run_checks(store, day, restated=7) if not c.ok]
    assert [(c.name, c.level) for c in warn] == [("prices.restated", "warn")] and "7 closing prices" in warn[0].detail


def test_a_split_judged_real_passes(store, tmp_path):
    """FMP's split does not match the price: once a person judged it (kind = split, day = split date), real or wrong,
    splits.consistent passes (the update leaves a split judged wrong out of the data). Verdicts of other kinds do not count."""
    from quantlab.data.quality import MemoryReviews
    wrong_split = broken(store, tmp_path, "splits", lambda d: d.assign(ratio=d["ratio"].replace(4.0, 1.5)))
    day = date(2022, 6, 3)
    when = wrong_split.read("splits", where="sid = ? and ratio = 1.5", params=[K.SPLIT_4_FOR_1])["date"].iloc[0]
    reviews = MemoryReviews()
    split = lambda: {c.name: c for c in run_checks(wrong_split, day, reviews=reviews)}["splits.consistent"]   # noqa: E731
    reviews.set("cap", K.SPLIT_4_FOR_1, when.date(), "real")
    assert not split().ok
    reviews.set("split", K.SPLIT_4_FOR_1, when.date(), "wrong")
    assert split().ok
    reviews.set("split", K.SPLIT_4_FOR_1, when.date(), "real")
    assert split().ok


def test_a_stuck_split_lists_what_to_judge(store, tmp_path):
    """Blocked splits are put into items one by one (ql data review walks them for a person to judge): sid, ticker, split date, ratio, the two days' closes, and the converted multiple."""
    wrong_split = broken(store, tmp_path, "splits", lambda d: d.assign(ratio=d["ratio"].replace(4.0, 1.5)))
    when = wrong_split.read("splits", where="sid = ? and ratio = 1.5", params=[K.SPLIT_4_FOR_1])["date"].iloc[0]
    check = {c.name: c for c in run_checks(wrong_split, date(2022, 6, 3))}["splits.consistent"]
    [item] = check.items
    assert (item["kind"], item["sid"], item["day"], item["ratio"]) == ("split", K.SPLIT_4_FOR_1, f"{when:%Y-%m-%d}", 1.5)
    assert item["symbol"] and item["symbol"] in check.detail and "ql data review" in check.detail
    assert item["move"] == pytest.approx(item["close"] * 1.5 / item["prev_close"]) and not 0.5 <= item["move"] <= 2
    assert not {c.name: c for c in run_checks(store, date(2022, 6, 3))}["splits.consistent"].items   # a passing check gives none


def test_statements_align_by_fiscal_quarter_when_period_ends_disagree():
    """FMP sometimes gives the same period different period-ends in the three statements (MSTR 2026 Q3: income statement 10-25, the other two 09-30). Match by fiscal year and quarter,
    take the period-end that most agree on; if all three differ take the balance sheet's; ones too far apart are not the same period."""

    def row(d, fy, p, acc, **kw):
        return {"date": d, "fiscalYear": fy, "period": p, "acceptedDate": acc, "reportedCurrency": "USD", **kw}
    inc = [row("2026-10-25", "2026", "Q3", "2026-10-29 16:05:00", revenue=10),
           row("2026-06-30", "2026", "Q2", "2026-08-03 08:00:00", revenue=9),
           row("2026-03-31", "2026", "Q1", "2026-05-06 08:00:00", revenue=8),
           row("2025-12-31", "2025", "Q4", "2026-02-19 08:00:00", revenue=7)]
    bal = [row("2026-09-30", "2026", "Q3", "2026-11-02 08:00:00", totalAssets=100),
           row("2026-06-30", "2026", "Q2", "2026-08-03 08:00:00", totalAssets=90),
           row("2026-04-02", "2026", "Q1", "2026-05-06 08:00:00", totalAssets=80),
           row("2025-09-30", "2025", "Q4", "2026-02-19 08:00:00", totalAssets=70)]           # 92 days apart: not the same period
    cf = [row("2026-09-30", "2026", "Q3", "2026-11-02 08:00:00", freeCashFlow=1),
          row("2026-07-26", "2026", "Q2", "2026-07-30 08:00:00", freeCashFlow=2),
          row("2026-03-29", "2026", "Q1", "2026-05-06 08:00:00", freeCashFlow=3),
          row("2025-12-31", "2025", "Q4", "2026-02-19 08:00:00", freeCashFlow=4)]
    t = parse.statement_rows(1, "Q", inc, bal, cf)
    assert t["period_end"].tolist() == [ts("2026-04-02"), ts("2026-06-30"), ts("2026-09-30")]
    assert t["revenue"].tolist() == [8, 9, 10] and t["fcf"].tolist() == [3, 2, 1] and t["total_assets"].tolist() == [80, 90, 100]
    assert t["known_date"].iloc[-1] == ts("2026-11-02")          # the latest received time among the three statements


def test_prices_and_actions_stay_on_sessions():
    """Prices on non-trading days are dropped; splits and dividends on closed days move to the next trading day (known_date is always a trading day)."""
    rows = [{"date": "2024-11-29", "adjClose": 10.0, "volume": 5}, {"date": "2024-11-30", "adjClose": 0.1, "volume": 1},
            {"date": "2024-11-28", "adjClose": 0.2, "volume": 1}]
    assert parse.price_rows(3, rows)["date"].tolist() == [ts("2024-11-29")]
    sp = parse.split_rows(3, [{"date": "2001-09-12", "numerator": 2, "denominator": 1},
                               {"date": "1954-05-05", "numerator": 3, "denominator": 1}])     # anything before the calendar starts is dropped
    assert sp["date"].tolist() == sp["known_date"].tolist() == [ts("2001-09-17")]
    dv = parse.dividend_rows(3, [{"date": "2024-11-28", "dividend": 0.5}, {"date": "2024-11-29", "dividend": 0.1}])
    assert dv["ex_date"].tolist() == [ts("2024-11-29")] and dv["amount"].iloc[0] == pytest.approx(0.6)
