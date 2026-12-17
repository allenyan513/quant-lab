"""Fundamental objects and the field mapping table."""
import math
from datetime import date, datetime

import pandas as pd
import pytest

from quantlab.data import calendar as cal
from quantlab.engine import fundamental as fund
from quantlab.engine.exports import FieldNotMapped, ResearchBook, Symbol
from quantlab.testing import cases as K


@pytest.fixture
def qb(store):
    return ResearchBook(store, as_of=datetime(2024, 6, 3, 0, 0))


def _get(f, path):
    obj = f
    for part in path.split("."):
        obj = getattr(obj, part)
    return obj


def test_every_row_resolves(qb):
    fm = fund.field_map()
    cs = qb._ctx.section().frame
    for r in fm.rows:
        if r["kind"] != "special":
            assert r["source"] in cs.columns, f"fields.csv {r['path']}: source {r['source']} is not a column of the cross-section"
        else:
            assert r["source"] in fund.SPECIALS, r["path"]
    for f in qb.fundamentals([qb.symbol("C030"), qb.symbol("SPY")]):
        for path in fm.paths():
            _get(f, path)                                                # every row can fetch a value without raising


def test_twelve_months_by_hand(qb):
    """Two companies computed by hand: the sum of the latest four quarters, the value of the latest period."""
    portal = qb.portal
    for sid in (K.FIRST_ORDINARY, K.FIRST_ORDINARY + 1):
        st = portal.statements([sid], "Q", last=4, columns=["net_income", "operating_income", "total_debt",
                                                             "total_equity"])
        f = qb.fundamentals(Symbol(sid, "x"))
        inc = f.financial_statements.income_statement
        assert inc.net_income.twelve_months == pytest.approx(st["net_income"].sum())
        assert inc.operating_income.twelve_months == pytest.approx(st["operating_income"].sum())
        assert inc.net_income.three_months == pytest.approx(st["net_income"].iloc[0])
        bs = f.financial_statements.balance_sheet
        assert bs.invested_capital.value == pytest.approx(st["total_debt"].iloc[0] + st["total_equity"].iloc[0])
        assert f.financial_statements.period_ending_date == pd.Timestamp(st["period_end"].iloc[0]).to_pydatetime()
        assert f.valuation_ratios.earning_yield == pytest.approx(st["net_income"].sum() / f.market_cap)


def test_restated_before_and_after(store):
    before = cal.prev_session(cal.prev_session(K.RESTATED_KNOWN))
    qb1 = ResearchBook(store, as_of=datetime.combine(before, datetime.min.time().replace(hour=23)))
    qb2 = ResearchBook(store, as_of=datetime(2022, 3, 17, 9, 0))
    s = Symbol(K.RESTATED, "r")
    v1 = qb1.fundamentals(s).financial_statements.income_statement.net_income.twelve_months
    v2 = qb2.fundamentals(s).financial_statements.income_statement.net_income.twelve_months
    st1 = qb1.portal.statements([K.RESTATED], "Q", last=4, columns=["net_income"])
    st2 = qb2.portal.statements([K.RESTATED], "Q", last=4, columns=["net_income"])
    assert pd.Timestamp(K.RESTATED_PERIOD) in set(st1["period_end"]) and set(st1["period_end"]) == set(st2["period_end"])
    q1 = st1.set_index("period_end").loc[pd.Timestamp(K.RESTATED_PERIOD)]
    q2 = st2.set_index("period_end").loc[pd.Timestamp(K.RESTATED_PERIOD)]
    assert (q1["version"], q2["version"]) == (1, 2)
    assert v2 - v1 == pytest.approx(q2["net_income"] - q1["net_income"])
    assert v2 != pytest.approx(v1)


def test_unmapped_field_names_full_path(qb):
    f = qb.fundamentals(qb.symbol("C030"))
    with pytest.raises(FieldNotMapped, match=r"financial_statements\.income_statement\.foo_bar"):
        _ = f.financial_statements.income_statement.foo_bar.twelve_months
    with pytest.raises(FieldNotMapped, match="not_a_field"):
        _ = f.not_a_field
    assert not hasattr(f, "not_a_field")                     # also AttributeError: hasattr works as usual


def test_primary_share_and_security_type(qb):
    a, b = qb.fundamentals([Symbol(K.CLASS_A, "a"), Symbol(K.CLASS_B, "b")])
    assert a.security_reference.is_primary_share is False
    assert b.security_reference.is_primary_share is True
    assert a.company_reference.company_id == b.company_reference.company_id
    assert b.security_reference.security_type == "ST00000001"
    spy = qb.fundamentals(qb.symbol("SPY"))
    assert spy.security_reference.security_type != "ST00000001"
    assert spy.has_fundamental_data is False
    adr = qb.fundamentals(Symbol(K.ADR, "adr"))
    assert adr.security_reference.is_depositary_receipt is True


def test_missing_is_nan(qb):
    f = qb.fundamentals(Symbol(K.NO_STATEMENTS, "n"))
    assert f.has_fundamental_data is False
    assert math.isnan(f.financial_statements.income_statement.net_income.twelve_months)
    assert f.financial_statements.file_date is None
    assert math.isnan(f.operation_ratios.roic.one_year)
    neg = qb.fundamentals(Symbol(K.NEGATIVE_CAPITAL, "n"))
    assert math.isnan(neg.operation_ratios.roic.one_year)       # invested capital <= 0: no ROIC


def test_matches_feature_table(store):
    """For the same rating day, the fundamental object's ROIC, earnings yield and the features table agree.
    The same for foreign-currency statements (FOREIGN, CURRENCY_SWITCH): statement amounts are all converted to USD at D-1's exchange rate."""
    d = date(2024, 6, 3)
    qb = ResearchBook(store, as_of=datetime.combine(d, datetime.min.time()))
    x = qb.portal.features(names=["roic", "earnings_yield"], on=d, grid="M", only_universe=False)
    funds = dict(zip(x.index, qb.fundamentals([Symbol(int(s), "x") for s in x.index]), strict=True))
    checked = 0
    for sid, row in x.iterrows():
        f = funds[sid]
        fresh = row["stmt_age_days"] is not pd.NA and row["stmt_age_days"] <= 200
        if not fresh:
            continue
        for mine, theirs in ((f.operation_ratios.roic.one_year, row["roic"]),
                             (f.valuation_ratios.earning_yield, row["earnings_yield"])):
            if pd.notna(theirs):
                assert mine == pytest.approx(theirs, rel=1e-9), (sid, mine, theirs)
                checked += 1
    assert checked > 100
    assert K.FOREIGN in x.index and pd.notna(x.loc[K.FOREIGN, "earnings_yield"])
