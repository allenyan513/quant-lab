"""A run's report as Markdown."""

from __future__ import annotations

import pandas as pd

from qf.analytics import performance as P


def _pct(v: float, digits: int = 1) -> str:
    return "" if pd.isna(v) else f"{v * 100:+.{digits}f}%"


def _table(df: pd.DataFrame, formats: dict) -> str:
    cols = list(df.columns)
    lines = ["| | " + " | ".join(cols) + " |", "|---" * (len(cols) + 1) + "|"]
    for idx, row in df.iterrows():
        cells = [formats.get(c, lambda v: f"{v}")(row[c]) for c in cols]
        lines.append(f"| {idx} | " + " | ".join(cells) + " |")
    return "\n".join(lines)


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
            f"| costs | {cfg['costs']['model']} |",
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

    y = P.by_year(strat, benches)
    out += ["## Year by year", "", _table(y, {**{c: _pct for c in y.columns if c != "months"},
                                              "months": lambda x: f"{int(x)}"}), ""]

    t = run.result
    years = len(strat) / 12
    out += ["## Trading", "", "| | |", "|---|---|",
            f"| one-way turnover / year (setup excluded) | {t.turnover_per_year():.0%} |",
            f"| costs / year | {t.daily['cost'].sum() / years * 100:.2f}% |",
            f"| holdings (median) | {t.daily['holdings'].median():.0f} |", ""]

    if run.french is not None and benches:
        first = next(iter(benches))
        reg = P.factor_regression(strat - benches[first], run.french)
        out += [f"## Known factors (active vs `{first}`)", "",
                f"Fama-French 5 + momentum, monthly, Newey-West t; R-squared {reg.attrs['R2']:.2f}, "
                f"{reg.attrs['months']} months.", "",
                _table(reg, {"coef": lambda x: f"{x:+.4f}", "NW t": lambda x: f"{x:+.1f}"}), ""]
    return "\n".join(out)
