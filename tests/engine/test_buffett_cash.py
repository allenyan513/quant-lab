"""strategies/buffett_strategy/pull_cash.py: Berkshire's cash series from the SEC's and FMP's figures (no network)."""

import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "strategies" / "buffett_strategy"))
import pull_cash  # noqa: E402


def facts(*rows):
    return {"facts": {"us-gaap": {"CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [
        {"end": end, "val": val, "filed": filed, "form": form} for end, val, filed, form in rows]}}}}}


def fmp(day, filed, cash, short):
    return {"date": day, "filingDate": filed, "cashAndCashEquivalents": cash, "shortTermInvestments": short}


def test_sec_cash_before_the_split_and_fmp_cash_plus_tbills_from_it():
    f = facts(("2016-09-30", 84, "2016-11-04", "10-Q"), ("2016-12-31", 28, "2017-02-27", "10-K"))
    t = pull_cash.combine(f, [fmp("2016-09-30", "2016-11-04", 80, 5), fmp("2016-12-31", "2017-02-27", 28, 58)])
    assert t["total_usd"].tolist() == [84, 86]                   # Q3: SEC cash only (T-bills were inside it)
    assert t["source"].str.startswith("SEC").tolist() == [True, False]
    assert pd.isna(t["tbills_usd"].iloc[0]) and t["tbills_usd"].iloc[1] == 58


def test_first_filing_wins_and_its_date_is_the_earliest_known():
    # 2008 Q4 first appears in the SEC feed as a comparison in a 2009 filing, then restated in 2010
    f = facts(("2008-12-31", 25, "2009-11-06", "10-Q"), ("2008-12-31", 26, "2010-03-01", "10-K"))
    t = pull_cash.combine(f, [fmp("2008-12-31", "2009-03-02", 99, 0)])
    assert t["total_usd"].iloc[0] == 25                          # the first filed value, not the restatement or FMP's
    assert t["known_date"].iloc[0] == pd.Timestamp("2009-03-02")  # the original 10-K's day, from FMP


def test_fmp_cash_when_the_sec_has_no_figure():
    t = pull_cash.combine(facts(), [fmp("2010-03-31", "2010-05-07", 22, 41)])
    assert t["total_usd"].iloc[0] == 22 and t["source"].iloc[0] == "FMP cash and cash equivalents"
