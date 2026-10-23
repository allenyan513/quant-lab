"""
explain.py  (P9.5 - what did the models learn?)
================================================
Reads data/p9/xy.parquet and the walk-forward scores of the earlier scripts.

    python explain.py

    STEP 1  Importance: which features does each model rely on?
    STEP 2  Shapes: does a model draw P8's cliff, or a straight line?
    STEP 3  Interactions: is 'A and B together' more than A plus B?
    STEP 4  Why no gain: how differently do the models rank stocks?

Three models are opened the same way: Ridge, LightGBM and NN3 (5 seeds).
Each is trained once on 2021-01 .. 2025-06 (labels known by 2025-07) and
looked at on the 13 months after, 2025-08 .. 2026-08 - data it never saw.

Each model is trained and examined in its OWN process: LightGBM and PyTorch
each bring their own OpenMP thread library, and on this Mac a process that
uses both crashes (segfault) or hangs.
"""

from __future__ import annotations

import multiprocessing as mp
import warnings
from concurrent.futures import ProcessPoolExecutor

import numpy as np
import pandas as pd
from sklearn.linear_model import Ridge

import linear
import walk_forward as wf
# lgbm (LightGBM) and mlp (PyTorch) are imported only inside the process of
# the model that needs them. In one process, PyTorch crashes if LightGBM was
# imported first, and LightGBM crashes once PyTorch has started its threads.

HOLD_FROM = pd.Period("2025-08", "M")
SAMPLE = 20_000                  # holdout rows used for the shape / interaction curves
GRID = [-0.4, -0.2, 0.0, 0.2, 0.4]   # feature values: ~Q1 .. Q5 inside the sector
SHAPES = ["volatility_12m", "return_on_capital", "momentum_12_1", "book_to_market", "size",
          "max_day_1m"]
PAIRS = [("momentum_12_1", "size"), ("book_to_market", "return_on_capital"),
         ("volatility_12m", "profitable"), ("momentum_12_1", "volatility_12m")]
SEED = 7

# What to notice, written AFTER running.
IMPORTANCE_NOTES = (
    "  -> On THIS holdout LightGBM (+0.113) and NN3 (+0.110) beat Ridge\n"
    "     (+0.100). Over the 44 walk-forward months they did not (9.3, 9.4):\n"
    "     one 13-month window is too short to judge - which is why P9 uses\n"
    "     the long walk-forward and paired tests.\n"
    "  -> Low volatility is everyone's most important feature, and the\n"
    "     flexible models lean on it far harder: LightGBM loses 0.021 of IC\n"
    "     without it (30% of its SHAP), Ridge 0.0054.\n"
    "  -> Beyond that the models disagree about WHICH features matter (rank\n"
    "     correlation of importances only 0.43-0.70): Ridge uses max day,\n"
    "     earnings yield and momentum, the network size and earnings yield,\n"
    "     LightGBM earnings yield, momentum and ROA. Redundant features can\n"
    "     stand in for each other (9.2). Ridge even does better without ROA\n"
    "     (-0.003)."
)
SHAPE_NOTES = (
    "  -> The DATA has P8's cliff: for volatility, return on capital,\n"
    "     momentum and max day, 60-100% of the whole Q1->Q5 move happens\n"
    "     between Q1 and Q2. For size the cliff is at the other end: the\n"
    "     smallest fifth (score +0.4) is the bad one. (Book-to-market's data\n"
    "     row is noise: it hardly moves at all, +0.01, so scaling blows up.)\n"
    "  -> LightGBM learns SOME of it: momentum 0, .82, .90, 1, 1 is a cliff.\n"
    "     The network draws gentle bends; Ridge, by construction, lines.\n"
    "  -> Models are partial (other features held fixed), the data row is\n"
    "     not: loss-makers are also volatile, so part of the data's cliff in\n"
    "     one feature belongs to another. A model need not copy it."
)
INTERACTION_NOTES = (
    "  -> The data HAS interactions, and big ones:\n"
    "     - momentum works in small companies (IC +0.085) far more than in\n"
    "       big ones (+0.035) - P8's 'mostly small companies';\n"
    "     - low volatility matters among LOSS-MAKERS (+0.147) and hardly\n"
    "       among profitable firms (+0.023) - P7's split check;\n"
    "     - momentum is stronger among volatile stocks (+0.074 vs +0.054).\n"
    "  -> The network and LightGBM found all three, in the right direction\n"
    "     (the network: momentum's effect twice as big in small companies).\n"
    "     Ridge cannot: it gives both halves the same effect.\n"
    "  -> One they got wrong: both say value matters more among LOW-quality\n"
    "     firms; the holdout data says the opposite.\n"
    "  -> So the flexible models did learn something real - STEP 4 shows\n"
    "     why it hardly changes the result."
)
AGREE_NOTES = (
    "  -> The learned models rank stocks almost the same way: 0.85 to 0.98.\n"
    "     The non-linear shapes and interactions re-order only the last ~10%\n"
    "     of the ranking - and in one month's noisy returns, that re-ordering\n"
    "     helps in some months and hurts in others (9.3, 9.4: better in about\n"
    "     half of the months).\n"
    "  -> Different reasons, same ranking: what Breiman (2001) called the\n"
    "     Rashomon effect - many models fit the data equally well, and their\n"
    "     explanations differ. Read any one model's importances with care.\n"
    "  -> Phase 1's fixed six are the most different (0.73-0.92): no momentum,\n"
    "     no volatility. Their 0.010 lower IC (9.2) is what that costs."
)


class NetEnsemble:
    """Five NN3s behind one predict(), so all models look the same here."""
    def __init__(self, nets):
        self.nets = nets

    def predict(self, x: pd.DataFrame) -> np.ndarray:
        import mlp
        rows = x.assign(y=0.0)
        return np.mean([mlp.predict(n, rows) for n in self.nets], axis=0)


MODELS = ["Ridge", "LightGBM", "NN3"]


def split() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    """Training window, holdout months, and the fixed sample of holdout rows."""
    d = pd.read_parquet(wf.OUT / "xy.parquet")
    lab = d[d["y"].notna()]
    train = lab[lab["month"] <= HOLD_FROM - 2]          # labels known by the end of HOLD_FROM - 1
    hold = lab[lab["month"] >= HOLD_FROM]
    return train, hold, hold.sample(SAMPLE, random_state=SEED)


def fit_model(name: str, train: pd.DataFrame):
    """One model, trained as in 9.2-9.4 (one refit)."""
    if name == "Ridge":
        alpha = linear.choose_alpha(lambda a: Ridge(alpha=a), linear.RIDGE_GRID, train, len(train))
        return Ridge(alpha=alpha * len(train)).fit(train[wf.FEATURES], train["y"])
    if name == "LightGBM":
        import lgbm
        return max((lgbm.fit_tree(train, p) for p in lgbm.GRID), key=lambda r: r[1])[0]
    import mlp
    cut = train["month"].max() - linear.VALID_MONTHS
    fit, val = train[train["month"] <= cut], train[train["month"] > cut]
    nets = []
    for s in mlp.SEEDS:
        _, e = mlp.train(mlp.LAYERS["NN3"], s, *mlp.tensors(fit), mlp.MAX_EPOCHS, val=mlp.tensors(val))
        nets.append(mlp.train(mlp.LAYERS["NN3"], s, *mlp.tensors(train), e)[0])
    return NetEnsemble(nets)


def examine(name: str) -> dict:
    """Runs in a fresh process: train one model, then measure everything
    STEPs 1-3 print. Returns plain tables."""
    train, hold, x = split()
    m = fit_model(name, train)
    out = {"holdout IC": linear.month_ic(m.predict(hold[wf.FEATURES]), hold)}
    rng = np.random.default_rng(SEED)
    drops = {}
    for f in wf.FEATURES:
        # Shuffle ONE feature across the stocks of each month: its link
        # to the return is broken, its distribution kept.
        xs = hold[wf.FEATURES].copy()
        xs[f] = hold.groupby("month")[f].transform(lambda c: rng.permutation(c.to_numpy()))
        drops[f] = out["holdout IC"] - linear.month_ic(m.predict(xs), hold)
    out["importance"] = pd.Series(drops)
    if name == "LightGBM":
        # LightGBM's own SHAP values: each feature's average absolute push.
        shap = np.abs(m.predict(hold[wf.FEATURES], pred_contrib=True)[:, :-1]).mean(axis=0)
        out["shap"] = pd.Series(shap / shap.sum(), index=wf.FEATURES)
    xf = x[wf.FEATURES]
    # Models score on different scales (a heavily shrunk Ridge predicts tiny
    # numbers with the same ORDER); effects are measured in units of the
    # model's own score spread.
    out["score std"] = float(np.std(m.predict(xf)))
    out["shapes"] = {f: np.array([curve(m, xf, {f: v}) for v in GRID]) for f in SHAPES}
    # A's effect (Q1 -> Q5) separately in the two halves of B. B keeps the
    # values the stocks really have: setting a yes/no feature like
    # 'profitable' to made-up values would ask the model about stocks that
    # do not exist.
    out["pairs"] = {(a, b): {half: curve(m, xf[mask], {a: 0.4}) - curve(m, xf[mask], {a: -0.4})
                             for half, mask in (("B low", xf[b] < 0), ("B high", xf[b] > 0))}
                    for a, b in PAIRS}
    return out


def examine_all() -> dict[str, dict]:
    ctx = mp.get_context("spawn")
    results = {}
    for name in MODELS:                       # one fresh process per model
        with ProcessPoolExecutor(max_workers=1, mp_context=ctx) as pool:
            results[name] = pool.submit(examine, name).result()
    return results


# ===========================================================================
# STEP 1 - IMPORTANCE
# ===========================================================================
def importance(res: dict[str, dict]) -> pd.DataFrame:
    wf.banner("STEP 1 - IMPORTANCE: WHICH FEATURES DOES EACH MODEL RELY ON?")
    for name in MODELS:
        print(f"  {name}: holdout IC {res[name]['holdout IC']:+.4f}")
    t = pd.DataFrame({name: res[name]["importance"] for name in MODELS})
    t["LightGBM |SHAP|"] = res["LightGBM"]["shap"]
    t = t.sort_values("Ridge", ascending=False)
    print("\nIC lost when one feature is shuffled within each month (holdout\n"
          f"{HOLD_FROM} .. 2026-08). Bigger = the model leans on it more; ~0 = ignored;\n"
          "negative = the model does better without it. Last column: LightGBM's SHAP\n"
          "share (sums to 1), from the trees themselves.\n")
    print(t.to_string(formatters={**{n: "{:+.4f}".format for n in MODELS}, "LightGBM |SHAP|": "{:.0%}".format}))
    print("\nRank correlation of the importances: "
          + ", ".join(f"{a} vs {b} {t[a].corr(t[b], method='spearman'):+.2f}"
                      for a, b in (("Ridge", "LightGBM"), ("Ridge", "NN3"), ("LightGBM", "NN3"))))
    if IMPORTANCE_NOTES:
        print(f"\nWhat to notice:\n{IMPORTANCE_NOTES}")
    return t


# ===========================================================================
# STEP 2 - SHAPES
# ===========================================================================
def curve(m, x: pd.DataFrame, setting: dict) -> float:
    """Average prediction over the sample with some features fixed."""
    return float(m.predict(x.assign(**setting)).mean())


def shapes(res: dict[str, dict], x: pd.DataFrame) -> None:
    wf.banner("STEP 2 - SHAPES: DOES A MODEL DRAW P8'S CLIFF, OR A STRAIGHT LINE?")
    rows = {}
    cols = [f"{v:+.1f}" for v in GRID]
    for f in SHAPES:
        curves = {name: (res[name]["shapes"][f], res[name]["score std"]) for name in MODELS}
        # What the data itself says: the average label per fifth of the feature.
        fifth = pd.cut(x[f], [-0.51, -0.3, -0.1, 0.1, 0.3, 0.51], labels=cols)
        curves["data"] = (x.groupby(fifth, observed=True)["y"].mean().to_numpy(), x["y"].std())
        for name, (ys, spread) in curves.items():
            move = ys[-1] - ys[0]
            rows[(f, name)] = {**dict(zip(cols, (ys - ys[0]) / move)), "Q1->Q5 (in std)": move / spread}
    t = pd.DataFrame(rows).T
    t.index.names = ["feature", "model"]
    print("Partial dependence: set ONE feature to each value for all 20,000 sampled\n"
          "holdout stocks, keep the rest as they are, average the prediction.\n"
          "Columns ~ Q1 (-0.4) .. Q5 (+0.4) inside the sector, each row scaled to\n"
          "go from 0 at Q1 to 1 at Q5: a straight line reads 0, .25, .5, .75, 1;\n"
          "a cliff reads 0, .8, .9, 1, 1. 'Q1->Q5': the total move, in standard\n"
          "deviations of the model's score (data: of the label). 'data' = the\n"
          "actual average label per fifth, NOT holding the other features fixed.\n")
    print(t.to_string(formatters={**{c: "{:.2f}".format for c in cols}, "Q1->Q5 (in std)": "{:+.2f}".format}))
    if SHAPE_NOTES:
        print(f"\nWhat to notice:\n{SHAPE_NOTES}")


# ===========================================================================
# STEP 3 - INTERACTIONS
# ===========================================================================
def interactions(res: dict[str, dict], hold: pd.DataFrame) -> None:
    wf.banner("STEP 3 - INTERACTIONS: IS 'A AND B TOGETHER' MORE THAN A PLUS B?")
    rows = {}
    for a, b in PAIRS:
        r = {}
        for name in MODELS:
            p, spread = res[name]["pairs"][(a, b)], res[name]["score std"]
            r[f"{name}: B low"] = p["B low"] / spread
            r[f"{name}: B high"] = p["B high"] / spread
        # The data: the IC of A inside each half of B, on all holdout rows.
        for half, mask in (("B low", hold[b] < 0), ("B high", hold[b] > 0)):
            h = hold[mask]
            r[f"data IC: {half}"] = linear.month_ic(h[a].to_numpy(), h)
        rows[f"{a} | B = {b}"] = r
    t = pd.DataFrame(rows).T
    print("Stocks split by B: below vs above the middle of their sector (B low / B\n"
          "high; for 'size', HIGH = small - the score is 'smaller is better'). In\n"
          "each half, the model's effect of moving A from Q1 to Q5 (in std of its\n"
          "score), and the data's IC of A in that half. An interaction = the two\n"
          "halves differ. Ridge, a straight line, gives both halves the same effect.\n")
    print(t.to_string(float_format=lambda v: f"{v:+.3f}"))
    if INTERACTION_NOTES:
        print(f"\nWhat to notice:\n{INTERACTION_NOTES}")


# ===========================================================================
# STEP 4 - HOW DIFFERENTLY DO THE MODELS RANK STOCKS?
# ===========================================================================
def agreement(d: pd.DataFrame) -> None:
    wf.banner("STEP 4 - WHY NO GAIN: HOW DIFFERENTLY DO THE MODELS RANK STOCKS?")
    base = pd.read_parquet(wf.OUT / "scores_baselines.parquet")
    lin = pd.read_parquet(wf.OUT / "scores_linear.parquet")
    trees = pd.read_parquet(wf.OUT / "scores_lgbm.parquet")
    nets = pd.read_parquet(wf.OUT / "scores_mlp.parquet")
    s = pd.DataFrame({"IC-weighted": base["IC-weighted, all 18 (learned)"], "Ridge": lin["Ridge"],
                      "LightGBM": trees["LightGBM"], "NN3": nets["NN3"],
                      "Phase 1's 6": base["equal weight, Phase 1's 6"]})
    test = d["month"] >= wf.TEST_FROM
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        c = s[test].groupby(d.loc[test, "month"]).corr(method="spearman").groupby(level=1).mean()
    c = c.loc[s.columns, s.columns]
    print("Walk-forward scores of the test months (9.1-9.4): rank correlation between\n"
          "two models' scores of the same stocks, averaged over the 44 months.\n")
    print(c.to_string(float_format=lambda v: f"{v:.2f}"))
    if AGREE_NOTES:
        print(f"\nWhat to notice:\n{AGREE_NOTES}")


def main() -> None:
    res = examine_all()
    _, hold, x = split()
    importance(res)
    shapes(res, x)
    interactions(res, hold)
    agreement(pd.read_parquet(wf.OUT / "xy.parquet"))


if __name__ == "__main__":
    main()
