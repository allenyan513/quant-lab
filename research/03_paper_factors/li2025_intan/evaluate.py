"""Steps 6 and 7: backtest and stress tests. Reads the INTAN computed by build.py, joins the platform's answers (load_panel), and measures three things:

1. The paper's trading rule: monthly INTAN quintiles, equal weight, top - bottom, minus commission and slippage (10bp one-way).
2. The platform's ruler: 12-month S/A/B/C/D tiers, share of the S tier beating SPY - share of the universe (the pass bar for long-term grades).
3. Stress tests: double costs, value weighting, large / small caps only, excluding tech and healthcare, annual rebalancing (the paper's way),
   terciles / deciles, two simplified formulas (no regression, R&D only).

Periods: 2008–2022 overlaps the paper's sample; 2023 on is outside the paper's sample; 2025-06 on is after the paper was published (only the 1-month answers are long enough).

    QUANTLAB_DATA=~/Github/quant-lab/data uv run python research/03_paper_factors/li2025_intan/evaluate.py INTAN.parquet OUTDIR
"""
import json
import sys
from pathlib import Path

import matplotlib
import numpy as np
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402

from quantlab.core.settings import load  # noqa: E402
from quantlab.data.store import Store  # noqa: E402
from quantlab.research.grading import evaluate, newey_west_t, summarise  # noqa: E402
from quantlab.research.panel import load_panel  # noqa: E402
from quantlab.research.plots import STYLE  # noqa: E402

PAPER_END = pd.Timestamp("2023-01-01")          # paper sample ends 2022-12
PUBLISHED = pd.Timestamp("2025-06-01")          # arXiv 2025-05-22
COST = 0.0010                                   # 10bp one-way: commission + slippage
OTHERS = ["gross_profitability", "roic", "earnings_yield", "low_volatility", "momentum_12_1"]


def periods(s: pd.Series) -> dict:
    """Mean and t of a monthly series over the three periods."""
    out = {}
    for name, m in {"all": slice(None), "2008–2022 (overlaps the paper)": s.index < PAPER_END,
                    "2023 on (outside the paper's sample)": s.index >= PAPER_END, "2025-06 on (after publication)": s.index >= PUBLISHED}.items():
        x = s[m].dropna()
        out[name] = {"mean": float(x.mean()) if len(x) else None, "t": _f(newey_west_t(x, 3)), "n": int(len(x))}
    return out


def _f(v):
    return None if v is None or not np.isfinite(v) else float(v)


def long_short(d: pd.DataFrame, col: str, groups: int = 5, weight: str = "ew", cost: float = COST,
               annual: bool = False) -> pd.Series:
    """Each month split by col into groups; monthly return of top group - bottom group, minus turnover x one-way cost. annual=True: form groups each January, hold 12 months."""
    x = d.dropna(subset=[col, "ret_1m"]).copy()
    x["g"] = x.groupby("date")[col].transform(lambda v: pd.qcut(v.rank(method="first"), groups, labels=False))
    if annual:
        jan = x[x["date"].dt.month == 1][["sid", "date", "g"]]
        jan = jan.assign(year=jan["date"].dt.year).drop(columns="date")
        x = x.drop(columns="g").assign(year=x["date"].dt.year).merge(jan, on=["sid", "year"])
    x["w0"] = x["market_cap"] if weight == "vw" else 1.0
    rows = []
    prev = {}
    for date, g in x.groupby("date"):
        r, turn = 0.0, 0.0
        for leg, sign in ((groups - 1, 1), (0, -1)):
            m = g[g["g"] == leg]
            w = (m["w0"] / m["w0"].sum()).set_axis(m["sid"])
            r += sign * float((w * m["ret_1m"].to_numpy()).sum())
            old = prev.get(leg, pd.Series(dtype=float))
            turn += float(w.sub(old, fill_value=0).abs().sum())
            prev[leg] = w
        rows.append((date, r - cost * turn, turn))
    s = pd.DataFrame(rows, columns=["date", "ret", "turn"]).set_index("date")
    s = s.iloc[1:]                                    # the first month builds the position; its turnover doesn't count
    s.attrs["turnover"] = float(s["turn"].mean())
    return s["ret"]


def ruler(d: pd.DataFrame, col: str) -> dict:
    ev = evaluate(d, d[col], horizon=12)
    r, checks = summarise(ev)
    main = ev["main"]
    main.index = pd.to_datetime(main.index)
    return {"main": _f(r["main"]), "main_t": _f(r["main_t"]), "S-D": _f(r["S-D"]), "S-D_t": _f(r["S-D_t"]),
            "passed": r["过线"], "guardrails": r["护栏"], "coverage": _f(r["coverage"]), "changed": _f(r["changed"]),
            "by_period": {k: v for k, v in periods(main).items() if not k.startswith("2025")},
            "hit": {g: _f(r[g]) for g in "SABCD"}, "base": _f(r["base"])}, main


def main(src: str, outdir: str) -> int:
    out = Path(outdir)
    out.mkdir(parents=True, exist_ok=True)
    store = Store(load().data_root)
    fac = pd.read_parquet(src)
    fac["date"] = pd.to_datetime(fac["date"])
    d = load_panel(store, horizons=(1, 12), columns=["market_cap", "universe_rank", *OTHERS])
    d["date"] = pd.to_datetime(d["date"])
    d = d.merge(fac[["date", "sid", "intan", "intan_raw", "rd_only", "sga_invest", "group", "sector"]],
                on=["date", "sid"], how="left")
    print(f"Panel {len(d)} rows, {d['date'].nunique()} grade dates; INTAN coverage {d['intan'].notna().mean():.1%}")
    res: dict = {"coverage": float(d["intan"].notna().mean()),
                 "coverage_by_sector": d.groupby("sector")["intan"].apply(lambda v: v.notna().mean()).round(3).to_dict()}

    # correlation with existing factors (rank correlation per grade date, then averaged)
    res["rank_corr"] = {c: float(d.groupby("date")[["intan", c]].apply(
        lambda g: g.corr(method="spearman").iloc[0, 1]).mean()) for c in OTHERS}

    # 1. The paper's rule
    base = long_short(d, "intan")
    res["paper_rule"] = {"turnover_per_month": base.attrs["turnover"], "periods": periods(base)}
    gross = long_short(d, "intan", cost=0.0)
    res["paper_rule_gross"] = periods(gross)
    q = d.dropna(subset=["intan", "ret_1m"]).copy()
    q["g"] = q.groupby("date")["intan"].transform(lambda v: pd.qcut(v.rank(method="first"), 5, labels=False))
    res["quintile_mean_ret"] = {
        name: (q[m].groupby(["date", "g"])["ret_1m"].mean().groupby("g").mean() * 100).round(3).tolist()
        for name, m in {"2008–2022": q["date"] < PAPER_END, "2023+": q["date"] >= PAPER_END}.items()}

    # 2. The platform's ruler
    res["ruler"], main_series = ruler(d, "intan")

    # 3. Stress tests
    big = d["universe_rank"] <= 1000
    no_tech = ~d["sector"].isin(["Technology", "Healthcare"])
    stress = {
        "baseline: quintiles, equal weight, 10bp one-way": base,
        "double costs (20bp one-way)": long_short(d, "intan", cost=2 * COST),
        "4x costs (40bp one-way)": long_short(d, "intan", cost=4 * COST),
        "value-weighted": long_short(d, "intan", weight="vw"),
        "large caps only (top 1000)": long_short(d[big], "intan"),
        "small caps only (1001–3000)": long_short(d[~big], "intan"),
        "excluding tech and healthcare": long_short(d[no_tech], "intan"),
        "tech and healthcare only": long_short(d[~no_tech], "intan"),
        "annual rebalance (the paper's way)": long_short(d, "intan", annual=True),
        "terciles": long_short(d, "intan", groups=3),
        "deciles": long_short(d, "intan", groups=10),
        "no regression: (R&D + all SG&A) / assets": long_short(d, "intan_raw"),
        "R&D / assets only": long_short(d, "rd_only"),
        "SG&A investment part only (regression residual)": long_short(d, "sga_invest"),
    }
    res["stress"] = {k: periods(v) for k, v in stress.items()}
    res["ruler_variants"] = {c: ruler(d, c)[0] for c in ["intan_raw", "rd_only"]}

    (out / "results.json").write_text(json.dumps(res, ensure_ascii=False, indent=1))
    _plot(base, gross, main_series, out / "intan.png")
    _print(res)
    return 0


def _plot(net: pd.Series, gross: pd.Series, main: pd.Series, path: Path) -> None:
    with plt.rc_context(STYLE):
        fig, (a, b) = plt.subplots(2, 1, figsize=(8, 6.4), sharex=True)
        for s, label, ls in ((gross, "before costs", "--"), (net, "after costs (10bp one-way)", "-")):
            a.plot((1 + s).cumprod(), ls, lw=1.4, label=label)
        a.axhline(1, color="0.6", lw=0.8)
        a.set_title("The paper's rule: monthly INTAN quintiles, top - bottom (equal weight), growth of $1")
        a.legend(loc="upper left", frameon=False)
        yearly = main.groupby(main.index.year).mean()
        b.bar(pd.to_datetime([f"{y}-07-01" for y in yearly.index]), yearly.values, width=250,
              color=["#2f7d4f" if v > 0 else "#b4453a" for v in yearly.values])
        b.axhline(0, color="0.6", lw=0.8)
        b.set_title("The platform's ruler: share of S tier beating SPY after a year - share of the universe (pp, averaged by grade year)")
        for ax in (a, b):
            ax.axvline(PAPER_END, color="0.3", lw=0.8, ls=":")
            ax.axvline(PUBLISHED, color="0.3", lw=0.8, ls=":")
        a.text(PAPER_END, a.get_ylim()[1], " paper sample ends", va="top", fontsize=8)
        a.text(PUBLISHED, a.get_ylim()[0], " paper published", va="bottom", fontsize=8)
        fig.tight_layout()
        fig.savefig(path)
        plt.close(fig)


def _print(res: dict) -> None:
    def line(name, p):
        cells = [f"{v['mean'] * 100:+.2f}% (t {v['t']:+.1f}, {v['n']}mo)" if v["mean"] is not None and v["t"] is not None
                 else "—" for v in p.values()]
        print(f"  {name:<28}" + "  ".join(f"{c:<24}" for c in cells))
    print("\nLong-short monthly return (high - low): " + "  ".join(res["paper_rule"]["periods"]))
    line("before costs", res["paper_rule_gross"])
    for k, v in res["stress"].items():
        line(k, v)
    print(f"  monthly turnover (both legs) {res['paper_rule']['turnover_per_month']:.2f}")
    print(f"Mean monthly return by quintile (low -> high): {res['quintile_mean_ret']}")
    r = res["ruler"]
    print(f"\nPlatform ruler (12 months): main {r['main']:+.2f} (t {r['main_t']:+.2f}), S-D {r['S-D']:+.2f} (t {r['S-D_t']:+.2f}), "
          f"passed {r['passed']}, guardrails {r['guardrails']}, coverage {r['coverage']:.0f}%")
    for k, v in r["by_period"].items():
        print(f"  {k}: {v['mean']:+.2f} (t {_t(v['t'])}, {v['n']} grade dates)")
    for c, v in res["ruler_variants"].items():
        print(f"  variant {c}: main {v['main']:+.2f} (t {v['main_t']:+.2f}), passed {v['passed']}")
    print(f"\nRank correlation with existing factors: { {k: round(v, 2) for k, v in res['rank_corr'].items()} }")


def _t(v):
    return "—" if v is None else f"{v:+.1f}"


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1], sys.argv[2]))
