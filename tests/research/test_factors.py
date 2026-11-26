"""三个基本面因子：手算的例子，加上假数据里特意安排的情况。"""
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantlab.data.portal import DataPortal
from quantlab.factors.api import build_features, inputs
from quantlab.factors.registry import FACTORS, Inputs, factor
from quantlab.testing import cases as K

ON = date(2024, 11, 15)


def _q(rows):
    """rows：(sid, 期末, 营业利润, 净利润, 债务, 权益) 的列表，同一个 sid 按期末从新到旧给。"""
    df = pd.DataFrame(rows, columns=["sid", "period_end", "operating_income", "net_income", "total_debt", "total_equity"])
    df["period_end"] = pd.to_datetime(df["period_end"])
    df["q"] = df.groupby("sid").cumcount()
    return df


def _x(rows, caps):
    base = pd.DataFrame({"market_cap": list(caps.values())}, index=pd.Index(list(caps), name="sid"))
    return Inputs(ON, base, _q(rows))


QUARTERS = ["2024-09-30", "2024-06-30", "2024-03-31", "2023-12-31"]


def test_hand_example():
    rows = []
    # 1：四期连续。营业利润 10+20+30+40=100，投入资本 200+300=500 → ROIC 0.2；净利润 4×5=20，市值 400 → 0.05
    rows += [(1, d, op, 5.0, 200.0, 300.0) for d, op in zip(QUARTERS, (10.0, 20.0, 30.0, 40.0), strict=True)]
    # 2：缺了 2024-03-31 那一期：四期不连续，TTM 为空
    rows += [(2, d, 10.0, 5.0, 100.0, 100.0) for d in ("2024-09-30", "2024-06-30", "2023-12-31", "2023-09-30")]
    # 3：最近一期 2024-03-31，到 11-15 是 229 天 > 200：算作未知
    rows += [(3, d, 10.0, 5.0, 100.0, 100.0) for d in ("2024-03-31", "2023-12-31", "2023-09-30", "2023-06-30")]
    # 4：债务缺失（按 0）、权益为负：投入资本 ≤ 0，ROIC 为空；盈利收益率照算
    rows += [(4, d, 10.0, 1.0, np.nan, -50.0) for d in QUARTERS]
    # 5：一期净利润缺失：净利润的 TTM 为空；营业利润四期齐全，ROIC = 40 / 20
    rows += [(5, d, 10.0, ni, 10.0, 10.0) for d, ni in zip(QUARTERS, (1.0, np.nan, 1.0, 1.0), strict=True)]
    x = _x(rows, {1: 400.0, 2: 100.0, 3: 100.0, 4: 80.0, 5: 100.0, 6: 100.0})     # 6：没有财报
    roic = FACTORS["roic"].func(x)
    ey = FACTORS["earnings_yield"].func(x)
    assert roic[1] == pytest.approx(0.2) and ey[1] == pytest.approx(0.05)
    assert roic[[2, 3, 4, 6]].isna().all() and roic[5] == pytest.approx(2.0)
    assert ey[[2, 3, 5, 6]].isna().all()
    assert ey[4] == pytest.approx(4.0 / 80.0)
    age = x.age_days()
    assert list(age[[1, 2, 3, 4, 5]]) == [46, 46, 229, 46, 46] and pd.isna(age[6])


def test_profit_stability_hand_example():
    ends = pd.date_range(end="2024-09-30", periods=8, freq="QE")[::-1]
    rows = [(1, d, 1.0, ni, 1.0, 1.0) for d, ni in zip(ends[:6], (10.0, 12.0, 8.0, 10.0, 11.0, 9.0), strict=True)]
    rows += [(2, d, 1.0, ni, 1.0, 1.0) for d, ni in zip(ends[:5], (10.0, 12.0, 8.0, 10.0, 11.0), strict=True)]
    rows += [(3, d, 1.0, ni, 1.0, 1.0) for d, ni in zip(ends, (-1.0, 1.0) * 4, strict=True)]
    x = _x(rows, {1: 1.0, 2: 1.0, 3: 1.0})
    s = FACTORS["profit_stability"].func(x)
    assert s[1] == pytest.approx(-np.sqrt(2) / 10)               # 均值 10，偏差平方和 10，样本方差 2
    assert pd.isna(s[2])                                         # 只有 5 个季度
    assert s[3] == pytest.approx(-np.std([-1.0, 1.0] * 4, ddof=1))


def test_inf_becomes_null(portal):
    @factor("_test_inf")
    def _inf(x):
        return pd.Series(np.inf, index=x.base.index)
    try:
        df = build_features(portal, [date(2024, 6, 3)], names=["_test_inf"])
        assert df["_test_inf"].isna().all()
    finally:
        del FACTORS["_test_inf"]


def test_duplicate_name_rejected():
    with pytest.raises(ValueError, match="registered twice"):
        factor("roic")(lambda x: None)


def _row(df, sid, on):
    r = df[(df["sid"] == sid) & (df["date"] == pd.Timestamp(on))]
    assert len(r) == 1, f"{sid} has no row on {on}"
    return r.iloc[0]


def test_negative_capital_has_no_roic(monthly):
    rows = monthly[monthly["sid"] == K.NEGATIVE_CAPITAL]
    assert len(rows) > 10 and rows["roic"].isna().all()
    assert rows["earnings_yield"].notna().any()


def test_no_statements(monthly):
    rows = monthly[monthly["sid"] == K.NO_STATEMENTS]
    assert len(rows) > 10
    assert rows[["roic", "earnings_yield", "profit_stability"]].isna().all().all()
    assert rows["stmt_age_days"].isna().all()


def test_late_filer_uses_previous_period(monthly, portal):
    before = _row(monthly, K.LATE_FILER, date(2023, 4, 3))       # 晚报的那一期 4 月 6 日才可知
    assert before["stmt_age_days"] == (date(2023, 4, 3) - date(2022, 9, 30)).days
    assert pd.notna(before["roic"]) and pd.notna(before["earnings_yield"])
    after = portal.at(None).session_offset(K.LATE_KNOWN, 1)      # 可知之后的第一个评级日
    df = build_features(portal, [after], grid="D")
    assert _row(df, K.LATE_FILER, after)["stmt_age_days"] == (after - K.LATE_PERIOD).days


def test_restated_changes_after_known(portal):
    before_day = K.RESTATED_KNOWN                                # 当天 00:00：版本 2 还看不到
    after_day = portal.at(None).session_offset(K.RESTATED_KNOWN, 1)
    xb, xa = inputs(portal, before_day), inputs(portal, after_day)
    qb = xb.q[(xb.q["sid"] == K.RESTATED) & (xb.q["period_end"] == pd.Timestamp(K.RESTATED_PERIOD))].iloc[0]
    qa = xa.q[(xa.q["sid"] == K.RESTATED) & (xa.q["period_end"] == pd.Timestamp(K.RESTATED_PERIOD))].iloc[0]
    assert (qb["version"], qa["version"]) == (1, 2)
    assert qb["q"] < 4 and qa["q"] < 4                           # 两天都在最近四个季度里
    drop = xb.ttm("net_income")[K.RESTATED] - xa.ttm("net_income")[K.RESTATED]
    assert drop == pytest.approx(0.2 * qb["net_income"])
    sb = FACTORS["profit_stability"].func(xb)[K.RESTATED]
    sa = FACTORS["profit_stability"].func(xa)[K.RESTATED]
    assert sb != sa


def test_stale_statements_are_unknown(portal):
    """最近一期的期末超过 200 天的，三个因子都为空，stmt_age_days 照填。用一个只看得到很旧财报的时点：
    把评级日放在数据之后很远的地方是不允许的，所以直接用 Inputs 换一个评级日。"""
    x = inputs(portal, date(2024, 6, 3))
    late = Inputs(date(2025, 6, 3), x.base, x.q)
    for name in ("roic", "earnings_yield", "profit_stability"):
        assert FACTORS[name].func(late).isna().all()
    assert (late.age_days().dropna() > 200).all()


def test_placeholder_statement_used_like_any_other(store):
    """接收时间是占位值（known_imputed）的那一期，到了推算的 known_date 就照常可用。"""
    p = DataPortal(store)
    q = p.statements([K.PLACEHOLDER], last=20)
    row = q[q["period_end"] == pd.Timestamp(K.PLACEHOLDER_PERIOD)].iloc[0]
    assert bool(row["known_imputed"])
    known = row["known_date"].date()
    day_after = p.session_offset(known, 1)
    x = inputs(p, day_after)
    q0 = x.q[(x.q["sid"] == K.PLACEHOLDER) & (x.q["q"] == 0)].iloc[0]
    assert q0["period_end"] == pd.Timestamp(K.PLACEHOLDER_PERIOD)
    x_before = inputs(p, known)
    q0b = x_before.q[(x_before.q["sid"] == K.PLACEHOLDER) & (x_before.q["q"] == 0)].iloc[0]
    assert q0b["period_end"] < pd.Timestamp(K.PLACEHOLDER_PERIOD)


def _raw(store, sid, known):
    """直接读磁盘上的财报（不换算），按时点取每期可见的最新版本，最近的在前。测试里手算用。"""
    st = store.read("statements", where="sid = ? and freq = 'Q' and known_date <= ?", params=[sid, known])
    return st.sort_values("version").drop_duplicates("period_end", keep="last").sort_values("period_end", ascending=False)


def _rate(store, cur, day):
    return store.read("fx_daily", where="currency = ? and date = ?", params=[cur, day])["usd_per_unit"].iloc[0]


def test_foreign_company_is_converted(store, portal):
    """FOREIGN 一直用加元：盈利收益率 = 加元 TTM 净利润 × D−1 的汇率 ÷ 美元市值；ROIC 是比率，换算前后一样。"""
    on = date(2024, 6, 3)
    x = inputs(portal, on, ["roic", "earnings_yield"])
    vt = portal.at(on).visible_through
    raw, rate = _raw(store, K.FOREIGN, vt).head(4), _rate(store, "CAD", vt)
    ey = FACTORS["earnings_yield"].func(x)[K.FOREIGN]
    assert ey == pytest.approx(raw["net_income"].sum() * rate / x.base.at[K.FOREIGN, "market_cap"], rel=1e-12)
    q0 = raw.iloc[0]
    roic = raw["operating_income"].sum() / (q0["total_debt"] + q0["total_equity"])
    assert FACTORS["roic"].func(x)[K.FOREIGN] == pytest.approx(roic, rel=1e-12)
    assert set(x.q.loc[x.q["sid"] == K.FOREIGN, "usd_rate"]) == {rate}


def test_currency_switch_is_converted_quarter_by_quarter(store, portal):
    """CURRENCY_SWITCH 在 2022 年一季度从欧元改成美元。2022-09-01 的最近四期是两期美元、两期欧元：
    欧元那两期按 D−1 的欧元汇率换成美元再加。"""
    on = date(2022, 9, 1)
    x = inputs(portal, on, ["roic"])
    vt = portal.at(on).visible_through
    raw = _raw(store, K.CURRENCY_SWITCH, vt).head(4)
    assert list(raw["currency"]) == ["USD", "USD", "EUR", "EUR"]
    eur = _rate(store, "EUR", vt)
    op = sum(r["operating_income"] * (eur if r["currency"] == "EUR" else 1.0) for _, r in raw.iterrows())
    q0 = raw.iloc[0]
    assert FACTORS["roic"].func(x)[K.CURRENCY_SWITCH] == pytest.approx(op / (q0["total_debt"] + q0["total_equity"]),
                                                                      rel=1e-12)


def test_missing_fx_gives_nan(fresh_store):
    """找不到汇率（删掉加元的汇率）：FOREIGN 的基本面因子全空，美元公司不受影响。"""
    from quantlab.data.store import Store
    on, names = date(2024, 6, 3), ["roic", "earnings_yield", "profit_stability"]
    before = build_features(DataPortal(fresh_store), [on], names=names).set_index("sid")
    fx = fresh_store.read("fx_daily", where="currency <> 'CAD'")
    txn = fresh_store.begin("test: drop the CAD rates")
    txn.write("fx_daily", fx)
    txn.commit()
    after = build_features(DataPortal(Store(fresh_store.root)), [on], names=names).set_index("sid")
    assert after.loc[K.FOREIGN, names].isna().all() and before.loc[K.FOREIGN, names].notna().all()
    pd.testing.assert_frame_equal(after.drop(index=K.FOREIGN), before.drop(index=K.FOREIGN))


def test_stale_fx_is_not_used(fresh_store):
    """汇率最多往前找 10 天：汇率表只到 2024-05-01 的话，5 月 7 日还能用，5 月 31 日就不用了。"""
    from quantlab.data.store import Store
    from quantlab.factors.api import fx_rates
    fx = fresh_store.read("fx_daily", where="date <= ?", params=[date(2024, 5, 1)])
    txn = fresh_store.begin("test: rates only through May 1")
    txn.write("fx_daily", fx)
    txn.commit()
    p = DataPortal(Store(fresh_store.root))
    near = fx_rates(p.at(date(2024, 5, 8)))                      # 能看到 5 月 7 日：最近的汇率是 6 天前的
    assert set(near.index) == {"CAD", "EUR"}
    assert near["CAD"] == fx[(fx["currency"] == "CAD")].sort_values("date")["usd_per_unit"].iloc[-1]
    assert fx_rates(p.at(date(2024, 6, 3))).empty               # 能看到 5 月 31 日：最近的汇率是 30 天前的


def test_non_usd_company_in_store(fresh_store):
    """在假数据里把一家美元公司的报表全部改成加元：盈利收益率正好乘上 D−1 的加元汇率，ROIC 不变；其余公司不变。"""
    from quantlab.data.store import Store
    sid, on = 30, date(2024, 6, 3)
    before = build_features(DataPortal(fresh_store), [on], names=["roic", "earnings_yield"])
    st = fresh_store.read("statements", where="sid = ?", params=[sid])
    st["currency"] = "CAD"                                       # 全部改成加元：每一期乘同一个汇率
    txn = fresh_store.begin("test: switch to CAD")
    txn.append("statements", st)
    txn.commit()
    p = DataPortal(Store(fresh_store.root))
    after = build_features(p, [on], names=["roic", "earnings_yield"])
    b, a = before.set_index("sid"), after.set_index("sid")
    rate = _rate(fresh_store, "CAD", p.at(on).visible_through)
    assert a.at[sid, "earnings_yield"] == pytest.approx(b.at[sid, "earnings_yield"] * rate, rel=1e-12)
    assert a.at[sid, "roic"] == pytest.approx(b.at[sid, "roic"], rel=1e-12)
    pd.testing.assert_frame_equal(a.drop(index=sid), b.drop(index=sid))
