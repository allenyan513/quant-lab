"""The hand-checked market caps (qf/data/caps.py, cap_reviews.csv)."""

import numpy as np
import pandas as pd
import pytest

from qf import Context, Data
from qf.calendar import Calendar
from qf.data import caps
from qf.data.update import month_end_rows

M = pd.Period


def well_formed(r: pd.DataFrame) -> None:
    assert r["sid"].str.fullmatch(r"\d{10}").all()
    assert (r["last"].isna() | (r["first"] <= r["last"])).all()
    for sid, g in r.groupby("sid"):                      # a company's ranges never overlap
        g = g.sort_values("first")
        ends = g["last"].fillna(M("2100-01", "M"))
        assert (g["first"].iloc[1:].to_numpy() > ends.iloc[:-1].to_numpy()).all(), sid


def test_the_reviews_file_is_well_formed():
    r = caps.reviews()
    well_formed(r)
    assert {"DGLY", "NAKA", "EROC"} <= set(r.loc[r["verdict"] == "wrong", "ticker"])
    assert {"IBKR", "SIRI"} <= set(r.loc[r["verdict"] == "real", "ticker"])


def toy_reviews():
    return pd.DataFrame({"sid": ["A", "B", "C"], "ticker": ["A", "B", "C"],
                         "first": pd.PeriodIndex(["2024-02", "2024-01", "2024-01"], freq="M"),
                         "last": pd.PeriodIndex(["2024-03", None, None], freq="M"),
                         "verdict": ["wrong", "wrong", "real"], "reason": ""})


def test_ranges_are_inclusive_and_an_empty_last_stays_open():
    m = pd.DataFrame({"sid": ["A"] * 4 + ["B", "C"],
                      "month": pd.PeriodIndex(["2024-01", "2024-02", "2024-03", "2024-04", "2030-01", "2024-05"],
                                              freq="M")})
    assert caps.is_bad(m, toy_reviews()).tolist() == [False, True, True, False, True, False]
    assert caps.judged(m, "real", toy_reviews()).tolist() == [False] * 5 + [True]


def month(rows):
    base = {"eligible": True, "price": 10.0, "ret": 0.0, "dollar_volume": 0.0, "trading_days": 20,
            "weightedAverageShsOut": 2e9, "mcap": 20e9}
    return pd.DataFrame([{**base, "ticker": r["sid"], **r} for r in rows])


def test_suspects_flag_shares_and_jumps_and_respect_the_verdicts():
    may = M("2024-05", "M")
    prev = month([{"sid": s, "month": may - 1, "mcap": 90e9} for s in "ACDE"] + [{"sid": "F", "month": may - 1}])
    cur = month([
        {"sid": "A", "month": may, "mcap": 90e9},                                   # listed wrong: skipped
        {"sid": "C", "month": may, "mcap": 90e9, "dollar_volume": 1e9},             # shares, but judged real
        {"sid": "D", "month": may, "mcap": 90e9, "dollar_volume": 1e9},             # shares (4.5x, 0.06%/day)
        {"sid": "E", "month": may, "mcap": 90e9, "dollar_volume": 400e9},           # 4.5x but trades 22%/day
        {"sid": "F", "month": may, "mcap": 45e9, "weightedAverageShsOut": 4.5e9},   # jump 2.25x on a flat month
        {"sid": "G", "month": may, "mcap": 5e9, "weightedAverageShsOut": 1e6},      # under $10B: not asked
    ])
    rev = toy_reviews().assign(first=M("2024-01", "M"), last=pd.PeriodIndex([None] * 3, freq="M"))
    s = caps.suspects(pd.concat([prev, cur], ignore_index=True), may, rev)
    assert dict(zip(s["sid"], s["why"])) == {"D": "shares", "F": "jump"}
    assert s.loc[s["sid"] == "F", "jump_x"].item() == pytest.approx(2.25)
    assert "2 $10B+ market caps" in caps.describe(s, may)
    assert "nothing new" in caps.describe(s.iloc[:0], may)


def test_new_month_rows_carry_dollar_volume_like_p6():
    days = pd.bdate_range("2024-05-01", "2024-05-31")
    p = pd.DataFrame({"sid": "A", "ticker": "A", "date": days, "adj_close": 10.0, "volume": 1000.0, "ret": 0.0})
    p.loc[p.index[:2], "volume"] = 0.0
    sec = pd.DataFrame({"sid": ["A"], "sector": ["Tech"], "industry": ["x"], "exchange": ["NYSE"]})
    r = month_end_rows(p, Calendar(days), days[-1], pd.Series({"A": 1e9}), sec)
    assert r["dollar_volume"].item() == 10.0 * 1000 * (len(days) - 2)
    assert r["zero_volume_days"].item() == 2


def test_the_qf_universe_leaves_out_wrong_caps_and_p6_keeps_them(store):
    r = caps.reviews()
    dgly = r.loc[r["ticker"] == "DGLY", "sid"].item()
    qf_big = Context(Data(store), "2021-01-29").universe(min_mcap=10e9)
    assert dgly not in qf_big
    wrong = set(r.loc[r["verdict"] == "wrong", "sid"])
    for day in ("2019-06-28", "2021-02-26", "2022-06-30", "2026-09-30"):
        assert not wrong & set(Context(Data(store), day).universe(min_mcap=10e9)), day
    m = Data(store).table("monthly")
    raw = store.read("monthly")
    raw_ok = raw["eligible"].fillna(False).astype(bool).to_numpy()
    assert (raw_ok & ~m.set_index(["sid", "month"]).loc[list(zip(raw["sid"], raw["month"])), "eligible"]
            .to_numpy()).sum() == caps.is_bad(raw)[raw_ok].sum()


def test_every_reviewed_company_is_in_the_store(store):
    sids = set(store.read("securities")["sid"])
    assert set(caps.reviews()["sid"]) <= sids


def test_a_closed_real_range_was_looked_at_for_jumps_an_open_one_only_at_its_start():
    rev = toy_reviews().assign(last=pd.PeriodIndex(["2024-03", None, "2024-04"], freq="M"))
    rev.loc[2, "verdict"] = "real"
    rev = pd.concat([rev, rev.iloc[[2]].assign(sid="D", last=pd.NaT)], ignore_index=True)   # D: open from 2024-01
    m = pd.DataFrame({"sid": ["C", "C", "C", "D", "D"],
                      "month": pd.PeriodIndex(["2024-01", "2024-04", "2024-05", "2024-01", "2024-02"], freq="M")})
    assert caps.jump_seen(m, rev).tolist() == [True, True, False, True, False]


def test_a_verdict_is_written_as_a_person_would(tmp_path):
    f = tmp_path / "reviews.csv"
    f.write_text(caps.REVIEWS.read_text())
    before = f.read_text().splitlines()
    line = caps.add("0001876042", "CRCL", "2025-09", "2025-09", "real", "real;  newly listed,\n a jump from the IPO", f)
    assert line == '0001876042,CRCL,2025-09,2025-09,real,"real; newly listed, a jump from the IPO"\n'
    after = f.read_text().splitlines()
    assert [x for x in after if x != line.strip()] == before                 # nothing else moved
    real = [x for x in after if x.endswith(("real", '"')) and ",real," in x]
    i = real.index(line.strip())
    assert real[i - 1].split(",")[2] <= "2025-09" <= real[i + 1].split(",")[2]  # among its months
    well_formed(caps.reviews(f))
    caps.add("0001876042", "CRCL", "2025-10", "", "wrong", "x", f)              # open, after it: fine
    assert caps.reviews(f).query("ticker == 'CRCL'")["last"].isna().sum() == 1
    with pytest.raises(ValueError, match="overlaps"):
        caps.add("0001876042", "CRCL", "2026-01", "2026-02", "real", "x", f)
    with pytest.raises(ValueError, match="reason"):
        caps.add("0000000001", "X", "2025-01", None, "real", "  ", f)
    with pytest.raises(ValueError, match="before it starts"):
        caps.add("0000000001", "X", "2025-03", "2025-01", "real", "x", f)
