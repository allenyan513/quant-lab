"""The paper's regression part: build INTANFT as in section 2.2 of the paper, regress it on the Fama-French five factors (plus momentum), look at the intercept (alpha).

Paper (1993–2022): INTANFT = 0.006 + 0.118·MKTRF + 0.221·SMB - 0.647·HML - 0.633·RMW - 0.004·CMA,
intercept t = 15.17, R² = 0.806. That is, 0.6% excess return per month left after FF5.

Construction (paper): each June, split into big and small by the NYSE market-cap median, then into low / middle / high by INTAN;
INTANFT = (small high + big high)/2 - (small low + big low)/2, one return per month.
Ours: form groups on the first trading day of each July (INTAN visible at the time, market cap at the D-1 close), hold until the next June;
the NYSE median uses universe companies whose exchange is NYSE (today's exchange, not the historical one); INTAN split into three groups at 30% / 70%;
value-weighted within groups (the FF way), reweighted monthly by start-of-month market cap. Only the platform's universe (top 3000); the paper uses all stocks.

Fama-French factors: the platform's ff_factors table (Ken French data library, quantlab.research.ff). On the first run (2026-11-20)
the table didn't exist yet, so the file downloaded by the old project, legends/quant-lab/data/reference/french_monthly.parquet, was read; the conclusion is unchanged with the table.

    QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/ff_check.py \\
        INTAN.parquet OUTDIR
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.core.settings import load
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.research.ff import alpha, ff_factors
from quantlab.research.panel import load_panel

PAPER_END = pd.Timestamp("2023-01-01")
PAPER = {"alpha": 0.006, "mkt_rf": 0.118, "smb": 0.221, "hml": -0.647, "rmw": -0.633, "cma": -0.004, "r2": 0.806,
         "alpha_t": 15.17}


def intanft(d: pd.DataFrame, nyse: set, weight: str = "vw") -> pd.Series:
    """Monthly INTANFT return from the 2x3 sort, indexed by month (Period M)."""
    form = d[(d["date"].dt.month == 7) & d["intan"].notna()].copy()
    rows = []
    for date, g in form.groupby("date"):
        cut = g.loc[g["sid"].isin(nyse), "market_cap"].median()
        lo, hi = g["intan"].quantile([0.3, 0.7])
        g = g.assign(size=np.where(g["market_cap"] >= cut, "B", "S"),
                     level=np.select([g["intan"] <= lo, g["intan"] >= hi], ["L", "H"], "M"),
                     year=date.year)
        rows.append(g[["sid", "year", "size", "level"]])
    members = pd.concat(rows)
    x = d.dropna(subset=["ret_1m"]).copy()
    x["year"] = np.where(x["date"].dt.month >= 7, x["date"].dt.year, x["date"].dt.year - 1)    # July to the next June
    x = x.merge(members, on=["sid", "year"])
    x["w"] = x["market_cap"] if weight == "vw" else 1.0
    port = x.groupby(["date", "size", "level"]).apply(
        lambda g: (g["w"] * g["ret_1m"]).sum() / g["w"].sum(), include_groups=False).unstack(["size", "level"])
    f = (port[("S", "H")] + port[("B", "H")]) / 2 - (port[("S", "L")] + port[("B", "L")]) / 2
    f.index = pd.to_datetime(f.index).to_period("M")
    return f.rename("INTANFT")


def main(src: str, outdir: str) -> int:
    store = Store(load().data_root)
    portal = DataPortal(store, as_of=None)
    sec = portal.securities()
    nyse = set(sec.index[sec["exchange"] == "NYSE"])
    fac = pd.read_parquet(src, columns=["date", "sid", "intan"])
    fac["date"] = pd.to_datetime(fac["date"])
    d = load_panel(store, horizons=(1,), columns=["market_cap"])
    d["date"] = pd.to_datetime(d["date"])
    d = d.merge(fac, on=["date", "sid"], how="left")

    ff = ff_factors(store)

    out = {"paper_1993_2022": PAPER}
    for weight in ("vw", "ew"):
        f = intanft(d, nyse, weight)
        f.index = f.index.to_timestamp()
        res = {}
        for name, m in {"all": slice(None), "2008–2022 (overlaps the paper)": f.index < PAPER_END,
                        "2023 on (outside the paper's sample)": f.index >= PAPER_END}.items():
            ff5, mom = alpha(f[m], ff, "ff5"), alpha(f[m], ff, "ff5_mom")
            res[name] = {"FF5": ff5, "FF5+Mom": mom, "mean": float(f[m].mean())}
        out[weight] = res
        _print(weight, res)
    Path(outdir, "ff_check.json").write_text(json.dumps(out, ensure_ascii=False, indent=1))
    return 0


def _print(weight: str, res: dict) -> None:
    print(f"\nINTANFT ({'value' if weight == 'vw' else 'equal'}-weighted within groups) regressed on FF5. Paper 1993–2022: intercept +0.60%/month (t 15.2), "
          f"HML -0.65, RMW -0.63, R² 0.81")
    for name, r in res.items():
        a, b = r["FF5"], r["FF5+Mom"]
        c, t, tn = a["coef"], a["t"], a["t_nw"]
        print(f"  {name} ({a['first']}..{a['last']}, {a['n']} months): mean {r['mean'] * 100:+.2f}%/month; "
              f"intercept {c['alpha'] * 100:+.2f}% (t {t['alpha']:+.1f}, NW {tn['alpha']:+.1f}); "
              f"HML {c['hml']:+.2f}, RMW {c['rmw']:+.2f}, SMB {c['smb']:+.2f}, CMA {c['cma']:+.2f}, R² {a['r2']:.2f}; "
              f"intercept with momentum {b['alpha'] * 100:+.2f}% (NW t {b['t_nw']['alpha']:+.1f})")


if __name__ == "__main__":
    raise SystemExit(main(*sys.argv[1:3]))
