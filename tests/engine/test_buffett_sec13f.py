"""strategies/buffett_strategy/sec13f.py: reading Berkshire's 13F filings (both formats) and putting a quarter together.
The filings here are made up, in the layout of the real ones."""
import sys
from pathlib import Path

import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "strategies" / "buffett_strategy"))
import sec13f  # noqa: E402

HEAD = """CONFORMED SUBMISSION TYPE:\t{form}
CONFORMED PERIOD OF REPORT:\t{period}
FILED AS OF DATE:\t\t{filed}
"""

TEXT = HEAD + """
Check here if Amendment [{amend}]; Amendment Number: ______
     This Amendment (Check only one.): [{restate}] is a restatement.
                                       [{adds}] adds new holdings entries.
Form 13F Information Table Entry Total:           {entries}
Form 13F Information Table Value Total:   ${total}
<TABLE>
Column 1          Title of    CUSIP        (In       Principal   (a) Shared- Shared-          Other           (a)      (b)     (c)
Name of Issuer      Class    Number     Thousands)    Amount $  Sole Defined  Other         Managers         Sole     Shared   None
- ----------------- -------- ------------ ----------- ----------- ---- ------- ------- -------------------- ----------- ------ -------
<S>               <C>      <C>          <C>         <C>         <C>  <C>     <C>     <C>                  <C>         <C>    <C>
American Express
Co.                  Com    025816 10 9     753,094  17,225,400         X            4, 2, 5, 17           17,225,400
                                          5,257,587 120,255,879         X            4, 14, 17            120,255,879
Wellpoint Inc.       Com   949773V 10 7     211,824   4,800,000         X            4, 9, 10, 11, 14, 17   4,800,000
</TABLE>
<PAGE>
<TABLE>
Column 1          Title of    CUSIP        (In       Principal
Name of Issuer      Class    Number     Thousands)    Amount $  Sole Defined  Other         Managers         Sole     Shared   None
<S>               <C>      <C>          <C>         <C>
Wells Fargo & Co.
Del                  Com    949746 10 1   1,556,542  53,489,420         X            4, 2, 5, 17           53,489,420
                                        -----------
      GRAND TOTAL                       ${total}
</TABLE>
"""

XML = HEAD + """
<XML>
<edgarSubmission xmlns="http://www.sec.gov/edgar/thirteenffiler">
  <formData><coverPage><amendmentInfo><amendmentType>{amend}</amendmentType></amendmentInfo></coverPage>
  <summaryPage><tableEntryTotal>2</tableEntryTotal><tableValueTotal>{total}</tableValueTotal></summaryPage></formData>
</edgarSubmission>
</XML>
<XML>
<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
  <infoTable><nameOfIssuer>APPLE INC</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>037833100</cusip>
    <value>{v1}</value><shrsOrPrnAmt><sshPrnamt>300000000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
  <infoTable><nameOfIssuer>APPLE INC</nameOfIssuer><titleOfClass>COM</titleOfClass><cusip>037833100</cusip>
    <value>{v2}</value><shrsOrPrnAmt><sshPrnamt>100000000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
</informationTable>
</XML>
"""


def _text(form="13F-HR", entries=4, total="7,779,047", amend=" ", restate=" ", adds=" "):
    return TEXT.format(form=form, period="20080331", filed="20080515", entries=entries, total=total,
                       amend=amend, restate=restate, adds=adds)


def test_text_table_rows_match_the_totals_it_states():
    f = sec13f.parse(_text())
    assert (f.form, str(f.period), str(f.filed), f.amendment) == ("13F-HR", "2008-03-31", "2008-05-15", None)
    assert len(f.rows) == 4 and f.rows["value"].sum() == 7_779_047
    assert f.rows["cusip"].tolist() == ["025816109", "025816109", "94973V107", "949746101"]   # the typo corrected
    assert f.rows["issuer"].iloc[0] == "American Express Co." and f.rows["issuer"].iloc[3] == "Wells Fargo & Co. Del"


def test_a_missed_row_fails_loudly():
    with pytest.raises(sec13f.ParseError, match="5"):
        sec13f.parse(_text(entries=5))
    with pytest.raises(sec13f.ParseError, match="add up"):
        sec13f.parse(_text(total="9,999,999"))


def test_text_amendment_kind():
    assert sec13f.parse(_text(form="13F-HR/A", amend="X", adds="X")).amendment == "NEW HOLDINGS"
    assert sec13f.parse(_text(form="13F-HR/A", amend="X", restate="X")).amendment == "RESTATEMENT"


def test_rows_sum_one_stock_across_berkshire_companies_in_dollars():
    r = sec13f.rows(sec13f.parse(_text()), "acc-1").set_index("cusip")
    assert r.loc["025816109", "shares"] == 17_225_400 + 120_255_879
    assert r.loc["025816109", "value_usd"] == (753_094 + 5_257_587) * 1000       # thousands before 2023
    assert r.loc["025816109", "known_date"] == pd.Timestamp("2008-05-15")


def test_xml_table_and_dollars_from_2023():
    text = XML.format(form="13F-HR", period="20240331", filed="20240515", amend="", total="180", v1="135", v2="45")
    f = sec13f.parse(text)
    assert len(f.rows) == 2 and f.amendment is None
    r = sec13f.rows(f, "acc-2")
    assert r["shares"].tolist() == [400_000_000] and r["value_usd"].tolist() == [180]   # already dollars


def test_a_quarter_is_the_original_plus_secret_positions_disclosed_later():
    base = pd.DataFrame({"date": pd.Timestamp("2020-09-30"), "known_date": pd.Timestamp("2020-11-16"),
                         "cusip": ["A", "B"], "put_call": "", "sh_prn": "SH", "issuer": ["a", "b"],
                         "title_of_class": "COM", "shares": [10, 20], "value_usd": [100, 200], "form": "13F-HR",
                         "amendment": "", "accession": "1"})
    later = base.iloc[:1].assign(known_date=pd.Timestamp("2021-02-16"), cusip="C", issuer="c", shares=5,
                                 value_usd=50, form="13F-HR/A", amendment="NEW HOLDINGS", accession="2")
    q = sec13f.quarters(pd.concat([base, later])).set_index("cusip")
    assert q["shares"].to_dict() == {"A": 10, "B": 20, "C": 5}
    assert q.loc["C", "known_date"] == pd.Timestamp("2021-02-16")      # public only once the amendment was filed
    # a restatement replaces the original instead of adding to it
    restated = base.assign(known_date=pd.Timestamp("2020-12-01"), shares=[11, 21], amendment="RESTATEMENT", accession="3")
    q = sec13f.quarters(pd.concat([base, restated])).set_index("cusip")
    assert q["shares"].to_dict() == {"A": 11, "B": 21}
    # an original and its restatement filed the same day count once (Berkshire, 2009 Q4), not twice
    same_day = base.assign(shares=[11, 21], amendment="RESTATEMENT", accession="4")
    q = sec13f.quarters(pd.concat([base, same_day])).set_index("cusip")
    assert q["shares"].to_dict() == {"A": 11, "B": 21}


def test_pick_symbol_prefers_the_us_listing():
    sys.modules.setdefault("sec13f", sec13f)
    import pull_13f
    assert pull_13f.pick_symbol([{"symbol": "AAPL.MX"}, {"symbol": "AAPL"}]) == "AAPL"
    assert pull_13f.pick_symbol([{"symbol": "AAPL.MX"}]) == "AAPL"
    assert pull_13f.pick_symbol([]) is None


WRAPPED = HEAD.format(form="13F-HR", period="20100930", filed="20101115") + """
Form 13F Information Table Entry Total:           2
Form 13F Information Table Value Total:   $1,059,998
Name of Issuer                  Class     Number    Thousands)   Amount $   Sole Defined  Other   Managers      Sole    Shared None
American Express Co.             Com   025816 10 9     723,984   17,225,400         X            4, 2, 5,
                                                                                                 17          17,225,400
                                                       336,014    7,994,634         X            4, 13, 17    7,994,634
"""

SAME_SHAPE = HEAD.format(form="13F-HR", period="20120331", filed="20120515") + """
Form 13F Information Table Entry Total:           1
Form 13F Information Table Value Total:   $541,020
Name of Issuer          of Class     CUSIP   (In Thousands)    Amount     Discretion     Managers      Sole    Shared   None
DAVITA INC           COM           23918K108        541,020   6,000,000 Shared-Defined 4, 8, 11      6,000,000     --      --
"""


def test_a_wrapped_managers_cell_is_not_a_row():
    f = sec13f.parse(WRAPPED)          # "17   17,225,400" on its own line looks like value + shares, but has no "X"
    assert f.rows["shares"].tolist() == [17_225_400, 7_994_634]


def test_a_name_shaped_like_a_cusip_does_not_hide_the_real_one():
    f = sec13f.parse(SAME_SHAPE)       # "DAVITA IN C" has a CUSIP's shape, but no digits
    assert f.rows["cusip"].tolist() == ["23918K108"]


def test_a_blank_in_the_hand_list_means_no_ticker(tmp_path, monkeypatch):
    sys.modules.setdefault("sec13f", sec13f)
    import pull_13f
    hand = tmp_path / "hand.csv"
    hand.write_text('cusip,symbol,note\n867914103,,"SunTrust: STI is now another company"\n94973V107,ELV,WellPoint\n')
    monkeypatch.setattr(pull_13f, "BY_HAND", hand)

    class Fmp:                          # FMP would answer the old ticker
        def get(self, endpoint, cusip):
            return [{"symbol": "STI"}] if cusip == "867914103" else [{"symbol": "AAPL"}]
    got = pull_13f.symbols(["867914103", "94973V107", "037833100"], tmp_path, Fmp())
    assert got == {"867914103": None, "94973V107": "ELV", "037833100": "AAPL"}
