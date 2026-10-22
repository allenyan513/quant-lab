"""
mlp.py  (P9.4 - a small neural network, PyTorch)
=================================================
Reads data/p9/xy.parquet and the scores of the earlier P9 scripts.

    python mlp.py

    STEP 1  NN3 (32-16-8), walk-forward, an average of 5 seeds
    STEP 2  Seeds and depth: how random is one network? does depth help?
    STEP 3  Better than Ridge and LightGBM? Paired tests
    STEP 4  The scoreboard: every P9 model so far

The network (Gu, Kelly & Xiu 2020's best, 'NN3'):

    18 features -> 32 -> 16 -> 8 -> 1 prediction

Each arrow multiplies by a weight matrix and adds a bias; between layers,
ReLU (max(0, z)) bends the line - that is where non-linearity and
interactions come from. Batch normalization keeps every layer's inputs on
one scale. Training = Adam, a few thousand stocks at a time, minimising the
squared error against y, with weight decay (Ridge's penalty, for networks).
"""

from __future__ import annotations

import time

import numpy as np
import pandas as pd
import torch
from torch import nn

import lgbm
import linear
import walk_forward as wf

REFIT = lgbm.REFIT     # every 3 months, as LightGBM
SEEDS = [1, 2, 3, 4, 5]
LAYERS = {"NN1": [32], "NN3": [32, 16, 8]}
BATCH, LR, DECAY = 4096, 1e-3, 1e-4
MAX_EPOCHS, PATIENCE = 60, 5
torch.set_num_threads(8)

# What to notice, written AFTER running.
FIT_NOTES = (
    "  -> The network lands where everything else did: IC +0.116, next to\n"
    "     Ridge (+0.117). The highest IC t (7.5) and share of good months\n"
    "     (80%) of the learned models - steadier, not stronger.\n"
    "  -> It stops after ~15-40 epochs; seed 1 twice stopped after ONE\n"
    "     (its validation error never improved): training is noisy, and\n"
    "     early stopping is doing most of the regularising.\n"
    "  -> 24% turnover, the highest: a larger gross spread (+1.92%) mostly\n"
    "     paid away in costs; net +1.06%, within noise of the others."
)
SEED_NOTES = (
    "  -> One NN3 alone scores +0.104 to +0.111 - WORSE than Ridge on every\n"
    "     seed. Two seeds' scores correlate only 0.72: each network learns\n"
    "     the same signal plus its own noise.\n"
    "  -> Averaging five cancels much of that noise: +0.116, above every\n"
    "     single seed. The ensemble is what lets a network catch up with a\n"
    "     straight line - which needs no seeds at all.\n"
    "  -> NN1 (one layer of 32) is at least as good as NN3 and less random:\n"
    "     as with the trees' depth (9.3), depth buys nothing here."
)
PAIR_NOTES = (
    "  -> vs Ridge: -0.001 to +0.000, |t| <= 0.3 - no difference.\n"
    "  -> NN1 vs LightGBM: +0.004, t 2.2. Before believing it: P9 has run\n"
    "     about 20 paired tests, and at 5% each one or two |t| > 2 are\n"
    "     expected by luck (Harvey, Liu & Zhu 2016's point). And it beats\n"
    "     the weakest tree variant only: LightGBM at depth 2 scores +0.117."
)
BOARD_NOTES = (
    "  -> Every LEARNED model, linear or not, lands on IC +0.114 to +0.118.\n"
    "     Ten methods, one answer: the flat maximum (9.2). 18 features and\n"
    "     68 months hold about this much signal, and any sensible weighting\n"
    "     finds it.\n"
    "  -> What does matter: learning from recent data at all (+0.013 over\n"
    "     Phase 1's fixed six, 9.2), and TURNOVER: the nets (+0.9 to +1.2%)\n"
    "     are ordered more by trading than by IC.\n"
    "  -> Long-only, Phase 1's slow six are the best (Q5 +0.23% a month\n"
    "     after costs): 8% turnover. The flexible models trade the most and\n"
    "     keep the least.\n"
    "  -> For 9.6: pick a simple model, then fight costs - quarterly\n"
    "     rebalancing, and no micro-cap shorts."
)


def network(hidden: list[int]) -> nn.Sequential:
    layers, width = [], len(wf.FEATURES)
    for h in hidden:
        layers += [nn.Linear(width, h), nn.BatchNorm1d(h), nn.ReLU()]
        width = h
    layers.append(nn.Linear(width, 1))
    return nn.Sequential(*layers)


def tensors(rows: pd.DataFrame) -> tuple[torch.Tensor, torch.Tensor]:
    x = torch.tensor(rows[wf.FEATURES].to_numpy(np.float32))
    y = torch.tensor(rows["y"].to_numpy(np.float32)).unsqueeze(1)
    return x, y


def train(hidden: list[int], seed: int, x: torch.Tensor, y: torch.Tensor, epochs: int,
          val: tuple[torch.Tensor, torch.Tensor] | None = None) -> tuple[nn.Module, int]:
    """Train for up to `epochs` passes over the data. With `val`, stop when
    the validation error has not improved for PATIENCE epochs and return
    the best epoch count; without it, run exactly `epochs`."""
    torch.manual_seed(seed)
    net = network(hidden)
    opt = torch.optim.AdamW(net.parameters(), lr=LR, weight_decay=DECAY)
    loss_fn = nn.MSELoss()
    best, best_epoch, best_state, waited = np.inf, epochs, None, 0
    for epoch in range(1, epochs + 1):
        net.train()
        order = torch.randperm(len(x))
        for i in range(0, len(x), BATCH):
            b = order[i:i + BATCH]
            opt.zero_grad()
            loss = loss_fn(net(x[b]), y[b])
            loss.backward()
            opt.step()
        if val is None:
            continue
        net.eval()
        with torch.no_grad():
            v = loss_fn(net(val[0]), val[1]).item()
        if v < best - 1e-7:
            best, best_epoch, waited = v, epoch, 0
            best_state = {k: t.clone() for k, t in net.state_dict().items()}
        else:
            waited += 1
            if waited >= PATIENCE:
                break
    if best_state is not None:
        net.load_state_dict(best_state)
    return net, best_epoch


def predict(net: nn.Module, rows: pd.DataFrame) -> np.ndarray:
    net.eval()
    with torch.no_grad():
        return net(torch.tensor(rows[wf.FEATURES].to_numpy(np.float32))).squeeze(1).numpy()


def walk_net(d: pd.DataFrame, hidden: list[int], seeds: list[int]
             ) -> tuple[dict[int, pd.Series], pd.DataFrame]:
    """Walk-forward, one network per seed, as LightGBM: early-stop on the
    last 12 months of the window, then retrain on the whole window for the
    epoch count found. Predictions are kept per seed."""
    preds = {s: pd.Series(np.nan, index=d.index) for s in seeds}
    log, nets, last_train = [], {}, None
    for t, tr, test in wf.walk(d, refit=REFIT):
        if tr is not last_train:
            cut = tr["month"].max() - linear.VALID_MONTHS
            fit, val = tr[tr["month"] <= cut], tr[tr["month"] > cut]
            xf, yf = tensors(fit)
            xv, yv = tensors(val)
            xa, ya = tensors(tr)
            epochs = []
            for s in seeds:
                _, e = train(hidden, s, xf, yf, MAX_EPOCHS, val=(xv, yv))
                nets[s], _ = train(hidden, s, xa, ya, e)
                epochs.append(e)
            last_train = tr
            log.append({"refit at": str(t), "epochs (per seed)": " ".join(map(str, epochs))})
        for s in seeds:
            preds[s].loc[test.index] = predict(nets[s], test)
    return preds, pd.DataFrame(log)


def average(preds: dict[int, pd.Series]) -> pd.Series:
    return pd.concat(preds, axis=1).mean(axis=1)


# ===========================================================================
# STEP 1 - NN3, AVERAGED OVER 5 SEEDS
# ===========================================================================
def run(d: pd.DataFrame) -> dict[str, dict[int, pd.Series]]:
    wf.banner("STEP 1 - NN3 (32-16-8), WALK-FORWARD, AN AVERAGE OF 5 SEEDS")
    out, logs = {}, {}
    for name, hidden in LAYERS.items():
        start = time.time()
        out[name], logs[name] = walk_net(d, hidden, SEEDS)
        logs[name]["seconds"] = time.time() - start
    lin = pd.read_parquet(wf.OUT / "scores_linear.parquet")
    trees = pd.read_parquet(wf.OUT / "scores_lgbm.parquet")
    results = {"Ridge (9.2)": wf.evaluate(d.assign(score=lin["Ridge"])),
               "LightGBM (9.3)": wf.evaluate(d.assign(score=trees["LightGBM"])),
               "NN3, 5 seeds": wf.evaluate(d.assign(score=average(out["NN3"])))}
    print(f"Refit every {REFIT} months. Each refit: early-stop each seed on the last\n"
          f"{linear.VALID_MONTHS} months (at most {MAX_EPOCHS} epochs, patience {PATIENCE}), retrain on the\n"
          "whole window for that many epochs; the score is the mean of the 5 seeds.\n"
          f"Time: NN3 {logs['NN3']['seconds'].iloc[0]:.0f}s.\n")
    wf.table(results)
    print("\nEpochs chosen at each refit (one number per seed):\n")
    print(logs["NN3"][["refit at", "epochs (per seed)"]].to_string(index=False))
    if FIT_NOTES:
        print(f"\nWhat to notice:\n{FIT_NOTES}")
    return out


# ===========================================================================
# STEP 2 - SEEDS AND DEPTH
# ===========================================================================
def seeds_and_depth(d: pd.DataFrame, out: dict[str, dict[int, pd.Series]]) -> None:
    wf.banner("STEP 2 - SEEDS AND DEPTH: HOW RANDOM IS ONE NETWORK? DOES DEPTH HELP?")
    rows = {}
    for name in LAYERS:
        ics = {s: wf.ic_series(d.assign(score=p)).mean() for s, p in out[name].items()}
        avg = wf.ic_series(d.assign(score=average(out[name]))).mean()
        rows[name] = {**{f"seed {s}": v for s, v in ics.items()},
                      "best - worst seed": max(ics.values()) - min(ics.values()),
                      "average of 5": avg}
    t = pd.DataFrame(rows).T
    print("Mean test IC of each single network, and of the average of the five.\n"
          "Same data, same settings - only the random starting weights and the\n"
          "order of the batches differ.\n")
    print(t.to_string(float_format=lambda v: f"{v:+.4f}"))
    corr = pd.concat(out["NN3"], axis=1)
    corr = corr[d["month"] >= wf.TEST_FROM].corr(method="spearman").to_numpy()
    print(f"\nNN3: average rank correlation between two seeds' scores: "
          f"{corr[~np.eye(len(SEEDS), dtype=bool)].mean():.2f}")
    if SEED_NOTES:
        print(f"\nWhat to notice:\n{SEED_NOTES}")


# ===========================================================================
# STEP 3 - PAIRED TESTS
# ===========================================================================
def paired(d: pd.DataFrame, out: dict[str, dict[int, pd.Series]]) -> None:
    wf.banner("STEP 3 - BETTER THAN RIDGE AND LIGHTGBM? PAIRED TESTS")
    lin = pd.read_parquet(wf.OUT / "scores_linear.parquet")
    trees = pd.read_parquet(wf.OUT / "scores_lgbm.parquet")
    refs = {"Ridge": wf.ic_series(d.assign(score=lin["Ridge"])),
            "LightGBM": wf.ic_series(d.assign(score=trees["LightGBM"]))}
    rows = {}
    for name in LAYERS:
        ic = wf.ic_series(d.assign(score=average(out[name])))
        for ref, r in refs.items():
            diff = ic - r
            rows[(f"{name}, 5 seeds", ref)] = {"IC difference": diff.mean(),
                                               "NW t": diff.mean() / wf.sf.newey_west_se(diff, 3),
                                               "months better": (diff > 0).mean()}
    t = pd.DataFrame(rows).T
    t.index.names = ["model", "vs"]
    print(t.to_string(formatters={"IC difference": "{:+.4f}".format, "NW t": "{:+.1f}".format,
                                  "months better": "{:.0%}".format}))
    if PAIR_NOTES:
        print(f"\nWhat to notice:\n{PAIR_NOTES}")


# ===========================================================================
# STEP 4 - THE SCOREBOARD
# ===========================================================================
def scoreboard(d: pd.DataFrame, out: dict[str, dict[int, pd.Series]]) -> None:
    wf.banner("STEP 4 - THE SCOREBOARD: EVERY P9 MODEL SO FAR")
    base = pd.read_parquet(wf.OUT / "scores_baselines.parquet")
    lin = pd.read_parquet(wf.OUT / "scores_linear.parquet")
    trees = pd.read_parquet(wf.OUT / "scores_lgbm.parquet")
    scores = {
        "equal weight, Phase 1's 6": base["equal weight, Phase 1's 6"],
        "equal weight, all 18": base["equal weight, all 18"],
        "IC-weighted, all 18": base["IC-weighted, all 18 (learned)"],
        "OLS": lin["OLS"], "Ridge": lin["Ridge"], "Lasso": lin["Lasso"],
        "LightGBM (tuned)": trees["LightGBM"], "LightGBM depth 2": trees["depth 2"],
        "NN1, 5 seeds": average(out["NN1"]), "NN3, 5 seeds": average(out["NN3"]),
        "[hindsight] low volatility alone": base["[hindsight] low volatility alone"],
    }
    results = {k: wf.evaluate(d.assign(score=v)) for k, v in scores.items()}
    print(f"Test months {wf.TEST_FROM} to 2026-08, all on the same stocks and rules.\n")
    wf.table(results)
    if BOARD_NOTES:
        print(f"\nWhat to notice:\n{BOARD_NOTES}")


def main() -> None:
    d = pd.read_parquet(wf.OUT / "xy.parquet")
    out = run(d)
    seeds_and_depth(d, out)
    paired(d, out)
    scoreboard(d, out)
    cols = {f"{n} seed {s}": p for n in out for s, p in out[n].items()}
    cols.update({f"{n}": average(out[n]) for n in out})
    pd.DataFrame(cols).assign(month=d["month"], symbol=d["symbol"]).to_parquet(wf.OUT / "scores_mlp.parquet")


if __name__ == "__main__":
    main()
