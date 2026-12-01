"""Step 5: compare the real implementation (vectorised) with the dumb method (loop over companies + normal equations) on lots of random data, so copying mistakes show up right away.

    uv run python research/03_paper_factors/li2025_intan/check_formula.py

The random data deliberately includes: missing R&D, missing SG&A, gaps between quarters, statements too old, negative assets, losses, revenue declines, small industries (falling back to sector),
companies with no industry. Plus one hand-computed example: when SG&A is exactly a linear function of revenue, the residual is 0 and INTAN = R&D / average total assets.
"""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from intan import ITEMS, compute_items, intan_from_items, reference  # noqa: E402

from quantlab.features.registry import Inputs  # noqa: E402

ON = date(2024, 6, 3)


def fake(seed: int, n: int = 300):
    rng = np.random.default_rng(seed)
    sids = np.arange(1, n + 1)
    industries = [f"ind{k}" for k in range(12)]
    ind = {s: (None if rng.random() < 0.03 else industries[min(int(rng.exponential(3)), 11)]) for s in sids}
    sec = {s: (None if ind[s] is None else f"sec{int(ind[s][3:]) % 3}") for s in sids}
    rows = []
    for s in sids:
        nq = rng.integers(5, 11)
        last_end = pd.Timestamp(ON) - pd.Timedelta(int(rng.choice([40, 70, 100, 250])), unit="D")
        size = np.exp(rng.normal(8, 2))
        for q in range(nq):
            gap = 91 if rng.random() > 0.02 else 120                      # occasional gap
            end = last_end - pd.Timedelta(int(q * 91 + (gap - 91) * (q > 3)), unit="D")
            rev = size * rng.lognormal(-1.5, 0.5)
            rows.append({
                "sid": s, "q": q, "period_end": end,
                "revenue": np.nan if rng.random() < 0.01 else rev,
                "sga_expense": np.nan if rng.random() < 0.02 else rev * rng.uniform(0.05, 0.6),
                "rd_expense": np.nan if rng.random() < 0.4 else rev * rng.uniform(0, 0.3),
                "net_income": rev * rng.normal(0.05, 0.2),
                "total_assets": size * (rng.uniform(0.8, 1.2) if rng.random() > 0.01 else -0.1),
            })
    q = pd.DataFrame(rows)
    base = pd.DataFrame(index=pd.Index(sids, name="sid"))
    return q, base, ind, sec


def vectorized(q, base, ind, sec):
    x = Inputs(ON, base, q)
    out = intan_from_items(compute_items(x), pd.Series(ind), pd.Series(sec))
    return out["intan"].dropna()


def main() -> int:
    seeds = range(200)
    worst, n_firms = 0.0, 0
    for seed in seeds:
        q, base, ind, sec = fake(seed)
        a = vectorized(q, base, ind, sec)
        b = pd.Series(reference(q, ON, list(base.index), ind, sec), dtype=float)
        if set(a.index) != set(b.index):
            print(f"Seed {seed}: different companies computed. Only in the real implementation: {sorted(set(a.index) - set(b.index))[:10]}; "
                  f"only in the dumb method: {sorted(set(b.index) - set(a.index))[:10]}")
            return 1
        diff = (a - b.reindex(a.index)).abs().max() if len(a) else 0.0
        worst = max(worst, diff)
        n_firms += len(a)
    print(f"Random data: {len(seeds)} sets x 300 companies, {n_firms} INTAN values compared, max difference {worst:.2e}")
    if worst > 1e-9:
        print("Mismatch")
        return 1

    # Hand-computed example: SG&A = 0.2 x revenue + constant, R&D = 10/quarter, total assets 1000 -> INTAN = 40 / 1000 = 0.04
    rows = []
    for s in range(1, 21):
        for k in range(8):
            rev = 100 + 10 * s + k
            rows.append({"sid": s, "q": k, "period_end": (pd.Timestamp("2024-03-31") - pd.DateOffset(months=3 * k)),
                         "revenue": rev, "sga_expense": 0.2 * rev + 5, "rd_expense": 10.0,
                         "net_income": 1.0, "total_assets": 1000.0})
    q = pd.DataFrame(rows)
    q[ITEMS] = q[ITEMS].astype(float)
    base = pd.DataFrame(index=pd.Index(range(1, 21), name="sid"))
    got = vectorized(q, base, {s: "ind" for s in range(1, 21)}, {s: "sec" for s in range(1, 21)})
    assert np.allclose(got, 0.04), got.describe()
    print("Hand-computed example: all SG&A is 'normal operations', INTAN = R&D / total assets = 0.04, matches")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
