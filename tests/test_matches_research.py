"""M1 acceptance: the imported store agrees with the research it came from.

Each check compares qf with an independent P6 / P10 output, so an import
mistake (wrong listing, wrong known session) shows up as a mismatch.
"""

import numpy as np
import pandas as pd
import pytest

from qf import Context, paths
from qf.data import caps

STUDY = (pd.Period("2021-01", "M"), pd.Period("2026-08", "M"))


def test_daily_returns_compound_to_p6_monthly(data):
    p = data.table("prices_daily")
    p = p[p["date"] >= "2021-01-01"]
    month = p["date"].dt.to_period("M")
    g = p.assign(month=month, ok=p["ret"].notna(), r=np.log1p(p["ret"]))
    agg = g.groupby(["sid", "month"]).agg(r=("r", "sum"), ok=("ok", "all"), n=("ret", "size"))
    agg = agg[agg["ok"]]
    m = data.table("monthly").set_index(["sid", "month"])["ret"]
    both = agg.join(m.rename("p6"), how="inner").dropna()
    both = both[both["n"] >= 15]                               # whole months only
    diff = (np.expm1(both["r"]) - both["p6"]).abs()
    match = (diff < 1e-6).mean()
    print(f"\n{len(both):,} company-months; daily compounds to P6's monthly return: {match:.2%}")
    assert match > 0.98


def test_eligible_is_p6_without_the_look_ahead(engine_data):
    m = engine_data.table("monthly").set_index(["sid", "month"])
    legacy = engine_data.table("p6_legacy").set_index(["sid", "month"])
    j = m[["eligible"]].join(legacy[["eligible", "glitch", "ret_next", "mcap", "price"]], rsuffix="_p6")
    j = j[(j.index.get_level_values("month") >= STUDY[0]) & (j.index.get_level_values("month") <= STUDY[1])]
    p6, qf = j["eligible_p6"].astype(bool), j["eligible"].astype(bool)
    only_qf = j[qf & ~p6]
    # ... or P6 had no market cap / a real price under $1 before the 10/26 fix (design doc 10e)
    explained = (only_qf["ret_next"].isna() | only_qf["glitch"].astype(bool)
                 | only_qf["mcap"].isna() | (only_qf["price"] < 1)).mean()
    print(f"\nstudy company-months {len(j):,}: P6 eligible {p6.sum():,}, qf {qf.sum():,}; "
          f"P6 ones qf keeps {(qf & p6).sum() / p6.sum():.2%}; qf-only {len(only_qf):,}, "
          f"{explained:.1%} of them P6 dropped for a missing NEXT return, a glitch or its old market cap")
    assert (qf & p6).sum() / p6.sum() > 0.995
    assert explained > 0.9


def test_sue_at_month_ends_matches_p10(data):
    s = pd.read_parquet(paths.DATA / "p10" / "signals_monthly.parquet", columns=["symbol", "month", "SUE"])
    s = s[(s["month"] >= pd.Period("2023-01", "M")) & (s["month"] <= STUDY[1])].dropna()
    ends = data.calendar.month_ends("2023-01-01", "2026-08-31")
    rows, hits = 0, 0
    for end in ends[::5]:                                      # every 5th month keeps it quick
        want = s[s["month"] == end.to_period("M")].set_index("symbol")["SUE"]
        got = Context(data, end).latest("earnings", want.index, ["sue"], max_age_days=120)["sue"]
        rows += len(want)
        hits += int(np.isclose(got.to_numpy(dtype=float), want.to_numpy(), rtol=1e-9, atol=0).sum())
    print(f"\nP10 SUE values at {len(ends[::5])} month ends: {hits:,} of {rows:,} identical ({hits / rows:.2%})")
    assert hits / rows > 0.99


def test_large_cap_universe(data, engine_data):
    end = pd.Timestamp("2026-08-31")
    big = Context(data, end).universe(min_mcap=10e9)
    legacy = engine_data.table("p6_legacy")
    m = data.table("monthly")
    p6 = legacy[(legacy["month"] == end.to_period("M")) & legacy["eligible"].astype(bool)]
    p6_big = m.merge(p6[["sid", "month"]], on=["sid", "month"])
    p6_big = set(p6_big.loc[(p6_big["mcap"] >= 10e9) & ~caps.is_bad(p6_big), "sid"])   # qf drops the wrong caps
    print(f"\n$10B+ at {end:%Y-%m-%d}: qf {len(big)}, P6 {len(p6_big)}, both {len(set(big) & p6_big)}")
    assert p6_big <= set(big)
    assert len(big) - len(p6_big) <= 5
