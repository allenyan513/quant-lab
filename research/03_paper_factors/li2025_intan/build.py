"""在真实数据上算每个月度评级日的 INTAN，存成一个 Parquet（不写 features 表，不改任何契约）。

    QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/build.py OUT.parquet

评级日和 features 表的月度网格一致（2008-01 起每月第一个交易日）。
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
    print(f"数据版本 {store.version}，{len(dates)} 个评级日 {dates[0].date()} .. {dates[-1].date()}", flush=True)
    parts, t0 = [], time.time()
    for i, d in enumerate(dates):
        parts.append(compute(portal, d.date()))
        if i % 24 == 0:
            p = parts[-1]
            u = p[p["in_universe"]]
            print(f"  {d.date()}  股票池 {len(u)}，INTAN 覆盖 {u['intan'].notna().mean():.0%}，"
                  f"退到 sector 的 {(u['group'] == 'sector').mean():.1%}  ({time.time() - t0:.0f}s)", flush=True)
    df = pd.concat(parts, ignore_index=True)
    df.to_parquet(out)
    print(f"写出 {out}：{len(df)} 行，用时 {time.time() - t0:.0f}s")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1]))
