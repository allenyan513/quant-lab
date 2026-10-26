"""A run's report as Markdown."""

from __future__ import annotations

import pandas as pd

from qf.analytics import performance as P


def _pct(v: float, digits: int = 1) -> str:
    return "" if pd.isna(v) else f"{v * 100:+.{digits}f}%"


def _aum(costs: dict) -> str:
    return f" (starting AUM ${costs['aum']:,.0f}, impact k {costs['k']})" if "aum" in costs else ""


def _table(df: pd.DataFrame, formats: dict) -> str:
    cols = list(df.columns)
    lines = ["| | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
    for idx, row in df.iterrows():
        cells = [formats.get(c, lambda v: f"{v}")(row[c]) for c in cols]
        lines.append(f"| {idx} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


def trials(run) -> list[str]:
    """How many versions were tried, and the Sharpe ratios deflated by it."""
    t = getattr(run, "trials", None)
    if not t:
        return []
    n = t["versions"]
    note = ("only one version so far, so the deflated Sharpe equals the probabilistic one"
            if n == 1 else f"the best of {n} versions with no skill would show the 'luck' Sharpe")
    out = ["## Trials", "",
           f"Family `{t['family']}`: **{n} version{'s' if n > 1 else ''} tried** ({t['runs']} runs since "
           f"{t['since']}){'' if t['registered'] else '; this run was not registered'}; {note}. "
           "PSR = probability the true Sharpe is above 0, DSR = above the luck Sharpe "
           "(Bailey & Lopez de Prado 2014; skew and fat tails allowed). Per year = monthly x sqrt(12).", "",
           "| | Sharpe / year | luck Sharpe / year | PSR | DSR |", "|---|---|---|---|---|"]
    for name, d in t["deflated"].items():
        label = "strategy" if name == "strategy" else f"active vs {name} (info ratio)"
        out.append(f"| {label} | {d['sharpe'] * 12 ** .5:+.2f} | {d['SR0'] * 12 ** .5:.2f} | "
                   f"{d['PSR']:.0%} | {d['DSR']:.0%} |")
    return out + [""]


def intervals(run) -> list[str]:
    a = getattr(run, "analysis", None) or {}
    c = a.get("confidence")
    if c is None:
        return []
    fmt = lambda k, v: f"{v:+.2f}" if ("Sharpe" in k or "ratio" in k) else _pct(v, 2 if "month" in k else 1)
    out = ["## How sure (block bootstrap)", "",
           f"{c.attrs['level']:.0%} intervals from {c.attrs['n']:,} resamples of {c.attrs['block']}-month blocks "
           "(neighbouring months stay together). An interval that crosses zero is not evidence of an edge.", "",
           "| | estimate | low | high |", "|---|---|---|---|"]
    out += [f"| {k} | {fmt(k, r['estimate'])} | {fmt(k, r['low'])} | {fmt(k, r['high'])} |" for k, r in c.iterrows()]
    return out + [""]


def exposures(run) -> list[str]:
    a = getattr(run, "analysis", None) or {}
    if "styles_active" not in a:
        return []
    st, se = a["styles_active"], a["sectors_active"]
    out = [f"## Exposures (active vs `{a['benchmark']}`)", "",
           "Style: the holdings' weighted z-score of each characteristic across the eligible universe, minus "
           "the benchmark's (+0.5 = half a standard deviation more). Sector: weight minus the benchmark's.", "",
           "| style | average | latest | lowest | highest |", "|---|---|---|---|---|"]
    out += [f"| {k} ({_style_col(k)}) | {st[k].mean():+.2f} | {st[k].iloc[-1]:+.2f} | {st[k].min():+.2f} | "
            f"{st[k].max():+.2f} |" for k in st.columns]
    big = se.abs().mean().sort_values(ascending=False).index[:6]
    out += ["", "| sector | average | latest | lowest | highest |", "|---|---|---|---|---|"]
    out += [f"| {k} | {_pct(se[k].mean())} | {_pct(se[k].iloc[-1])} | {_pct(se[k].min())} | {_pct(se[k].max())} |"
            for k in big]
    return out + [""]


def _style_col(name: str) -> str:
    from qf.analytics.exposures import STYLES
    return f"`{STYLES.get(name, name)}`"


def attribution(run) -> list[str]:
    a = getattr(run, "analysis", None) or {}
    t = a.get("attribution")
    if t is None or t.empty:
        return []
    out = [f"## Attribution (vs `{a['benchmark']}`, per month)", "",
           "Brinson-Fachler on the target weights and next month's stock returns: allocation = being in the "
           "right sectors, selection = the right stocks inside them.", "",
           _table(t, {c: lambda x: _pct(x, 3) for c in t.columns}), "",
           "| bridge | per month |", "|---|---|"]
    out += [f"| {k} | {_pct(v, 3)} |" for k, v in t.attrs["bridge"].items()]
    return out + [""]


def rolling(run) -> list[str]:
    a = getattr(run, "analysis", None) or {}
    r = a.get("rolling")
    if r is None:
        return []
    cols = [c for c in r.columns if c.startswith("active vs")]
    r = r.dropna(subset=cols)
    if r.empty:
        return []
    out = ["## Rolling 12 months", "", "| | windows | ahead | worst | best | latest |", "|---|---|---|---|---|---|"]
    for c in ["return", *cols]:
        s = r[c]
        out.append(f"| {c} | {len(s)} | {(s > 0).mean():.0%} | {_pct(s.min())} ({s.idxmin()}) | "
                   f"{_pct(s.max())} ({s.idxmax()}) | {_pct(s.iloc[-1])} |")
    return out + [""]


def markdown(run) -> str:
    cfg = run.config
    m = run.monthly
    strat = m["strategy"]
    benches = {k: m[k] for k in m.columns if k != "strategy"}
    out = [f"# {cfg['strategy']['name']} - run {run.id}", ""]
    if cfg["universe"] == "p6":
        out += ["> **Legacy universe (P6 `eligible`, looks one month ahead)** - for reproducing P5-P12 only.", ""]
    out += ["| setting | value |", "|---|---|",
            f"| strategy | `{cfg['strategy']['class']}` |",
            f"| params | `{cfg['strategy']['params']}` |",
            f"| schedule / fill | {cfg['strategy']['schedule']} / {cfg['fill']} |",
            f"| costs | {cfg['costs']['model']}{_aum(cfg['costs'])} |",
            *([f"| financing | borrow fees by size, margin {cfg['financing']['initial']:.0%} initial"
               f"{', with rf' if cfg['financing']['rf'] else ''} |"] if cfg.get("financing") else []),
            f"| decisions | {cfg['first_decision']} .. {cfg['last_decision']} ({cfg['decisions']}) |",
            f"| returns | {strat.index.min()} .. {strat.index.max()} ({len(strat)} months) |",
            f"| universe | {cfg['universe']} |",
            f"| data / code | `{cfg['data_version']}` / `{cfg['code_version']}` |", ""]

    s = pd.DataFrame({"strategy": P.summary(strat), **{k: P.summary(v.reindex(strat.index)) for k, v in benches.items()}}).T
    out += ["## Returns", "", _table(s.drop(columns=["months"]), {
        "return / year": _pct, "vol / year": _pct, "Sharpe (no rf)": lambda v: f"{v:.2f}",
        "max drawdown": _pct, "best month": _pct, "worst month": _pct}), ""]

    v = pd.DataFrame({k: P.versus(strat, b) for k, b in benches.items()}).T
    out += ["## Against each benchmark", "",
            "Active = strategy minus benchmark, net of the strategy's costs; t = Newey-West (3 lags).", "",
            _table(v, {"strategy / year": _pct, "benchmark / year": _pct,
                       "active / month": lambda x: _pct(x, 2), "NW t": lambda x: f"{x:+.1f}",
                       "info ratio": lambda x: f"{x:+.2f}", "months ahead": lambda x: f"{x:.0%}"}), ""]

    out += trials(run)
    out += intervals(run)

    y = P.by_year(strat, benches)
    out += ["## Year by year", "", _table(y, {**{c: _pct for c in y.columns if c != "months"},
                                              "months": lambda x: f"{int(x)}"}), ""]

    t = run.result
    years = len(strat) / 12
    out += ["## Trading", "", "| | |", "|---|---|",
            f"| one-way turnover / year (setup excluded) | {t.turnover_per_year():.0%} |",
            f"| costs / year | {t.daily['cost'].sum() / years * 100:.2f}% |",
            f"| holdings (median) | {t.daily['holdings'].median():.0f} |"]
    if "short" in t.daily and t.daily["short"].max() > 0:
        dd = t.daily
        out += [f"| long / short exposure (average) | {dd['long'].mean():.0%} / {dd['short'].mean():.0%} |",
                f"| financing / year (borrow fees, margin loan) | {dd['financing'].sum() / years * 100:.2f}% |",
                f"| margin calls | {int(dd['margin_call'].sum())} |"]
    if "participation" in t.trades:
        from qf.sim.capacity import participation
        p = participation(t.trades)
        out += [f"| trade / ADV, dollar-weighted median (95%) | {p['ADV share (median $)']:.2%} "
                f"({p['ADV share (95% $)']:.2%}) |",
                f"| dollars traded above 10% of ADV | {p['$ over 10% ADV']:.1%} |"]
    out += [""]

    out += exposures(run) + attribution(run) + rolling(run)

    if getattr(run, "capacity", None) is not None:
        out += [run.capacity.markdown()]

    if run.french is not None:
        first = next(iter(benches), None)
        reg = P.factor_regression(strat - benches[first] if first else strat, run.french)
        what = f"active vs `{first}`" if first else "the strategy's own return, no benchmark"
        out += [f"## Known factors ({what})", "",
                f"Fama-French 5 + momentum, monthly, Newey-West t; R-squared {reg.attrs['R2']:.2f}, "
                f"{reg.attrs['months']} months.", "",
                _table(reg, {"coef": lambda x: f"{x:+.4f}", "NW t": lambda x: f"{x:+.1f}"}), ""]
    return "\n".join(out)
