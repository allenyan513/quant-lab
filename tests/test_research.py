"""M3 acceptance: the IC study reproduces P10 / P11, and walk-forward purges."""

import numpy as np
import pandas as pd
import pytest

from qf import Data
from qf.research import labels
from qf.research.ic import CUTS, SIZES, Study, study
from qf.research.walk_forward import usable, walk_forward

# Within-sector IC (NW t), 2021-01 .. 2026-08: P10 single_signal / P11 report_card.
P10_SUE = {"all": (.026, 5.2), "$300M+": (.021, 3.8), "$1B+": (.022, 4.1), "$10B+": (.023, 3.1)}
P11_ROC = {"all": (.085, 9.3), "$300M+": (.050, 4.5), "$1B+": (.043, 3.8), "$10B+": (.024, 2.5)}
P10_SUE_YEARS = {"2021": .058, "2022": .020, "2023": .031, "2024": .020, "2025": .008, "2026": .017}


def sue(ctx, sids):
    return ctx.latest("earnings", sids, ["sue"], max_age_days=120)["sue"]


def roc(ctx, sids):
    return ctx.monthly(["return_on_capital"], sids)["return_on_capital"]


@pytest.fixture(scope="module")
def legacy(store):
    return Data(store, engine=True, universe="p6")


@pytest.mark.parametrize("score, want", [(sue, P10_SUE), (roc, P11_ROC)], ids=["sue", "roc"])
def test_ic_matches_the_research(legacy, score, want):
    s = study(score, "2021-01-01", "2026-08-31", universe="p6", label="p6", data=legacy)
    t = s.table(universes=("all", *CUTS))                  # P10 / P11 cut by dollar floors
    print("\n" + "  ".join(f"{u} {r['IC']:+.3f} ({r['NW t']:+.1f})" for u, r in t.iterrows()))
    for u, (ic, nwt) in want.items():
        assert t.loc[u, "IC"] == pytest.approx(ic, abs=0.001), u
        assert t.loc[u, "NW t"] == pytest.approx(nwt, abs=0.2), u
    if score is sue:
        y = s.by_year()
        for year, ic in P10_SUE_YEARS.items():
            assert y[year] == pytest.approx(ic, abs=0.001), year


def test_qf_labels_agree_with_p6(engine_data):
    qf = labels.forward(engine_data, 1, "qf")
    p6 = labels.forward(engine_data, 1, "p6")
    a, b = qf.stack(), p6.stack()
    both = pd.concat([a.rename("qf"), b.rename("p6")], axis=1, join="inner").dropna()
    both = both[both.index.get_level_values(0) >= pd.Period("2021-01", "M")]
    match = ((both["qf"] - both["p6"]).abs() < 1e-6).mean()
    print(f"\n{len(both):,} company-months: qf's next-month return = P6's ret_next for {match:.2%}")
    assert match > 0.98


def test_fifths_and_decay_run(engine_data):
    s = study(sue, "2023-01-01", "2026-08-31", data=engine_data, horizons=(1, 3))
    f = s.fifths("$10B+")
    assert list(f.index) == ["Q1", "Q2", "Q3", "Q4", "Q5", "Q5-Q1"]
    assert f.loc["Q5-Q1", "mean"] > 0                       # SUE's spread is positive at $10B+
    d = s.decay()
    assert list(d.index) == ["1m", "3m"] and d["months"].iloc[1] == d["months"].iloc[0] - 2


# --- size tiers on a made-up panel ------------------------------------------
def tier_panel() -> pd.DataFrame:
    """Two months of 3,001 companies. January: s0 is the biggest ($3,001M), down
    to s3000 ($1M). February: the order reversed, so a tier holds other names.
    s0 and s1 have no score: they still take rank 1 and 2 in January."""
    n = 3001
    sid = [f"s{i}" for i in range(n)]
    jan = pd.DataFrame({"month": pd.Period("2024-01", "M"), "sid": sid, "mcap": np.arange(n, 0, -1) * 1e6})
    feb = jan.assign(month=pd.Period("2024-02", "M"), mcap=np.arange(1, n + 1) * 1e6)
    p = pd.concat([jan, feb], ignore_index=True).assign(sector="x")
    p["score"], p["fwd_1"] = (p.index % 7).astype(float), (p.index % 5).astype(float)
    p.loc[p["sid"].isin(["s0", "s1"]), "score"] = np.nan
    return p


def test_size_tiers_are_ranks_within_each_month():
    s = Study(name="t", panel=tier_panel(), horizons=(1,), min_group=10, label="qf", universe="qf")

    def names(size, month):
        d = s._cut(size)
        return d.loc[d["month"] == pd.Period(month, "M"), "sid"]

    jan = {u: names(u, "2024-01") for u in SIZES}
    # January: rank = 1 + i for s{i}. Large = ranks 1..500 = s0..s499.
    assert (jan["large"].iloc[[0, -1]].tolist(), len(jan["large"])) == (["s0", "s499"], 500)
    assert (jan["mid"].iloc[[0, -1]].tolist(), len(jan["mid"])) == (["s500", "s1499"], 1000)
    assert (jan["small"].iloc[[0, -1]].tolist(), len(jan["small"])) == (["s1500", "s2999"], 1500)
    assert len(jan["all"]) == 3001                                   # s3000, rank 3001, is in no tier
    # February reversed: rank 1 = s3000, so large = s2501..s3000; s2500 is rank 501.
    feb = names("large", "2024-02")
    assert sorted(feb) == sorted(f"s{i}" for i in range(2501, 3001))
    assert "s2500" in names("mid", "2024-02").tolist()
    # The unscored s0 and s1 still hold ranks 1 and 2: large counts 498 scores, not 500.
    assert s.table(universes=("large",)).loc["large", "stocks / month"] == (498 + 500) / 2
    assert len(names("$1B+", "2024-01")) == 3001 - 999                  # s0..s2001: $3,001M down to $1,000M
    with pytest.raises(ValueError, match="size must be one of"):
        s._cut("huge")


# --- walk-forward on a made-up panel ----------------------------------------
def toy_panel(months=36, n=40, seed=0) -> pd.DataFrame:
    rng = np.random.default_rng(seed)
    m = pd.period_range("2020-01", periods=months, freq="M")
    p = pd.DataFrame({"month": np.repeat(m, n), "sid": np.tile([f"s{i}" for i in range(n)], months),
                      "sector": "x", "f": rng.normal(size=months * n)})
    p["fwd_1"] = 0.1 * p["f"] + rng.normal(size=len(p))
    p["fwd_3"] = p["fwd_1"]
    return p


def test_purge_rule():
    m = pd.Series(pd.period_range("2024-01", periods=6, freq="M"))
    dec = pd.Period("2024-06", "M")
    assert usable(m, dec, 1).tolist() == [True] * 5 + [False]      # May's 1-month label is known at June's end
    assert usable(m, dec, 3).tolist() == [True] * 3 + [False] * 3
    assert usable(m, dec, 1, embargo=2).tolist() == [True] * 3 + [False] * 3


@pytest.mark.parametrize("horizon, embargo", [(1, 0), (3, 0), (1, 2)])
def test_walk_forward_never_trains_on_unknown_labels(horizon, embargo):
    p = toy_panel()
    seen = {}

    class Mean:
        def __init__(self, X, y):
            self.coef = float((X["f"] * y).sum() / (X["f"] ** 2).sum())

    def fit(X, y):
        seen.setdefault("months", []).append(p.loc[X.index, "month"].max())
        return Mean(X, y)

    score = walk_forward(p, ["f"], fit, lambda model, X: model.coef * X["f"].to_numpy(), start="2022-06",
                         horizon=horizon, embargo=embargo, min_train_months=12, target="raw", min_group=5)
    tests = sorted(m for m in p["month"].unique() if m >= pd.Period("2022-06", "M"))
    for M, last_used in zip(tests, seen["months"]):
        assert last_used + horizon + embargo <= M
    assert score[p["month"] < pd.Period("2022-06", "M")].isna().all()
    assert score[p["month"] >= pd.Period("2022-06", "M")].notna().all()
    assert np.corrcoef(score.dropna(), p.loc[score.notna(), "f"])[0, 1] > 0.99
