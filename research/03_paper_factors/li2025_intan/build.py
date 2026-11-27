"""Compute INTAN on real data for every monthly grade date and save it as one Parquet (doesn't write the features table, changes no contract).

    QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/build.py OUT.parquet

Grade dates match the features table's monthly grid (first trading day of each month from 2008-01).
"""
import sys
import time
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from intan import compute  # noqa: E402

from quantlab.core.settings import load  # noqa: E402
from quantlab.data.portal import DataPortal  # noqa: E402
from quantlab.data.store import Store  # noqa: E402


def main(out: str) -> int:
    store = Store(load().data_root)
    portal = DataPortal(store, as_of=None)
    dates = sorted(pd.to_datetime(portal.table("features", ["date"], where="grid = 'M'")["date"].unique()))
    print(f"Data version {store.version}, {len(dates)} grade dates {dates[0].date()} .. {dates[-1].date()}", flush=True)
    parts, t0 = [], time.time()
    for i, d in enumerate(dates):
        parts.append(compute(portal, d.date()))
        if i % 24 == 0:
            p = parts[-1]
            u = p[p["in_universe"]]
            print(f"  {d.date()}  universe {len(u)}, INTAN coverage {u['intan'].notna().mean():.0%}, "
                  f"fell back to sector {(u['group'] == 'sector').mean():.1%}  ({time.time() - t0:.0f}s)", flush=True)
    df = pd.concat(parts, ignore_index=True)
    df.to_parquet(out)
    print(f"Wrote {out}: {len(df)} rows, took {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
