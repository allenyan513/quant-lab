"""report.html in a backtest's run directory: one file that opens in any browser, offline, with nothing else running (2026-12-03).

    write(run_dir) -> Path        read what the run left (run.json, charts/Equity.json, charts/Drawdown.json, trades.csv,
                                  positions.json) and write <run_dir>/report.html
    write_paper(data_root, name, account) -> Path | None
                                  the same page for a paper account (quantlab/live/paper.py), in <data>/paper/<name>/report.html

What it shows: full-run headline numbers, growth of $10,000 against the benchmark, percentage drawdowns,
calendar-year returns, and readable tables. Inline SVG works without JavaScript; optional inline JavaScript adds
chart inspection and a latest-year view. No external scripts, fonts or network requests.
Whatever is missing (a failed run, a run with no orders) is left out, never an error.
"""
from __future__ import annotations

import csv
import html
import json
import math
from datetime import date
from pathlib import Path

from quantlab.live import paper

from . import report_assets

HEADLINE = ("Total Return", "Annual Return", "Sharpe Ratio", "Max Drawdown", "Benchmark Annual Return", "Excess Annual Return",
            "Max Exposure")
LAST_FILLS = 50
W, H, PAD = 1040, 310, 76          # chart size in px, padding for the axis labels


def write(run_dir: Path) -> Path:
    run_dir = Path(run_dir)
    run = _json(run_dir / "run.json") or {}
    stats = run.get("statistics") or {}
    meta = (f"{run.get('run_id', run_dir.name)} · {run.get('start', '?')} to {run.get('end', '?')}"
            + "".join(f" · {k}={v}" for k, v in (run.get("params") or {}).items()))
    positions = _json(run_dir / "positions.json")
    page = _page(f"{run.get('name', run_dir.name)}: backtest {run.get('status', '')}", run.get("status") == "completed", meta,
                 run.get("error"), stats, _series(run_dir / "charts" / "Equity.json"), _series(run_dir / "charts" / "Drawdown.json"),
                 (positions.get("positions", []) if isinstance(positions, dict) else positions) or [], _csv(run_dir / "trades.csv"), "ql backtest",
                 "The run folder next to this file holds every number.",
                 extra=_evaluation(_json(run_dir / "evaluation.json")), exposure=_exposure(_csv(run_dir / "equity.csv")),
                 pnl=_side_pnl(_csv(run_dir / "equity.csv")))
    out = run_dir / "report.html"
    out.write_text(page, encoding="utf-8")
    return out


def write_paper(data_root: Path, name: str, account: str, broker: str = paper.SIM) -> Path | None:
    """report.html of a live account, in <data>/live/<name>/<broker>/ (quantlab/live/paper.py's files; a node writes it after
    every tick): the same page as a backtest's, from the account's index, its last day and its fills, plus its segments
    (one for each start of the strategy: a new account, a restart, changed code). None when the account has no days yet.
    broker: "sim" (simulated money) or "ibkr"."""
    index = paper.read_days(data_root, name, account, broker)
    accounts = paper.read_accounts(data_root, name, broker) or {}
    acct = next((a for a in accounts.get("accounts", []) if a["id"] == account), {})
    if not index or not index.get("days"):
        return None
    last = paper.read_day(data_root, name, account, date.fromisoformat(index["days"][-1]["day"]), broker)
    got = paper.fills(data_root, name, account, index["days"], limit=LAST_FILLS, broker=broker)
    fills = list(reversed(got["orders"]))                                 # oldest first, as trades.csv
    charts = index.get("charts") or {}
    segments = [[s["n"], s["start"], s.get("end") or "now", s.get("reason") or "", s["code"],
                 " ".join(f"{k}={v}" for k, v in (s.get("params") or {}).items())] for s in acct.get("segments", [])]
    meta = (f"account {account} · since {acct.get('start', '?')} · last day {index.get('latest')} · next open {index.get('next_open')}"
            f" · starting cash ${float(acct.get('cash') or 0):,.0f}")
    extra = ("<h2>Segments (one for each start of the strategy: the account carries on, what the strategy kept in memory starts fresh)</h2>"
             + _table(["#", "from", "to", "why", "code", "parameters"], segments)) if segments else ""
    out = Path(data_root) / paper.home(name, broker) / "report.html"
    page = _page(f"{name}: live trading ({broker})", acct.get("status", "running") == "running", meta, None, index.get("statistics") or {},
                 charts.get("Equity") or {}, charts.get("Drawdown") or {}, last.get("positions") or [], fills, "ql live",
                 f"Orders waiting for the next open: {len(last.get('orders_next') or [])}. Every day is in the a*/ folders next to this file.",
                 extra, total_fills=got["total"])
    out.write_text(page, encoding="utf-8")
    return out


def _page(title: str, ok: bool, meta: str, error, stats: dict, equity: dict, drawdown: dict, positions: list, fills: list,
          by: str, footer: str, extra: str = "", total_fills: int | None = None, exposure: dict | None = None,
          pnl: dict | None = None) -> str:
    parts = [f'<header><div class="eyebrow">QuantLab / saved results</div><h1>{_e(title)}</h1>',
             f'<p class="meta">{_e(meta)}</p></header>']
    if error:
        parts.append(f"<p class=error>{_e(error)}</p>")
    heads = [(k, stats[k]) for k in HEADLINE if k in stats]
    if heads:
        parts.append('<h2>Full-run summary</h2><p class="note">These numbers cover the whole run, even when a chart is zoomed. '
                     'For a period shorter than a year, lead with total return rather than the annualized return.</p>')
        parts.append('<div class="tiles">' + ''.join(
            f'<div><b>{_e(v)}</b><span>{_e(k)}</span><small>{_e(METRIC_HELP.get(k, ""))}</small></div>'
            for k, v in heads) + '</div>')
    equity = _clean_series(equity, ("Strategy", "Benchmark"))
    drawdown = _clean_series(drawdown, tuple(drawdown)[:1])
    charts = []
    if equity.get("Strategy"):
        charts.append({"id": "growth-chart", "title": "Growth of $10,000", "kind": "growth", "series": equity})
    if drawdown:
        charts.append({"id": "drawdown-chart", "title": "Drawdown from the previous peak", "kind": "drawdown", "series": drawdown})
    if exposure:
        charts.append({"id": "exposure-chart", "title": "How much money was invested?", "kind": "exposure", "series": exposure})
    if pnl:
        charts.append({"id": "pnl-chart", "title": "Which side made the money?", "kind": "pnl", "series": pnl})
    if charts:
        years = sorted({d[:4] for c in charts for pts in c["series"].values() for d, _ in pts})
        latest = years[-1]
        parts.append('<div class="toolbar interactive" hidden><div class="controls" role="group" aria-label="Chart period">'
                     '<button data-period="full" aria-pressed="true">Full run</button>'
                     + (f'<button data-period="latest" aria-pressed="false">Latest year · {_e(latest)}</button>' if len(years) > 1 else '')
                     + '</div><button id="print-report">Print / save as PDF</button></div>'
                     '<p id="chart-window" class="note">Full-run chart view · saved strategy and benchmark normalization.</p>')
        for chart in charts:
            growth = chart["kind"] == "growth"
            explanation = ('The saved growth curves shown as a hypothetical $10,000 investment. Both use the engine’s original '
                           'starting balance; the benchmark may move on the first trading day. Dividends are included. '
                           'A higher line means more money, on a linear dollar scale.' if growth else
                           'The percentage below the highest balance reached since the run began. At −20%, a $10,000 peak '
                           'has fallen to $8,000. Closer to 0% means a smaller fall. Zooming does not reset the peak.')
            if chart["kind"] == "pnl":
                explanation = ('Each side\u2019s profit since the start, as a share of the starting cash: Long from the stocks held, '
                               'Short from the stocks sold short (dividends and borrow fees included), Interest from the cash. '
                               'The three add up to the net profit. A falling Short line means the shorts cost money.')
            if chart["kind"] == "exposure":
                explanation = ('Exposure is holdings divided by equity after the close. 100% means fully invested; 80% '
                               'means about 20% remains in cash. Above 100% means net holdings exceed equity.')
                if "Gross" in chart["series"]:
                    explanation = ('Each side divided by equity after the close. Long is the value of the stocks held, Short the '
                                   'value of the stocks sold short, Gross the two added: 150% means $1.50 at work for each dollar '
                                   'of equity, even if the net (long − short) is only 50%.')
            parts.append(f'<section class="card"><h2>{_e(chart["title"])}</h2><p>{explanation}</p>'
                         + _legend(chart["series"]) + f'<div class="chart" id="{chart["id"]}">'
                         + _chart(chart["series"], tuple(chart["series"]), floor_zero=not growth, money=growth, title=chart["title"])
                         + f'</div><div class="readout interactive" id="{chart["id"]}-readout" hidden></div>'
                         '<p class="note hint">Hover to inspect a date, or focus the chart and use ← / →, Home or End.</p></section>')
        parts.append('<noscript>Charts show the full run without JavaScript. Enable JavaScript for date inspection and chart zoom.</noscript>')
        if equity.get("Strategy"):
            parts.append(_annual_returns(equity))
    if stats:
        parts.append('<section class="card"><h2>All saved statistics</h2><p>Exactly the values saved by the engine for this run.</p>'
                     + _table(["Metric", "Full-run value"], list(stats.items())) + '</section>')
    if positions:
        cols = [c for c in ("symbol", "quantity", "price", "value", "weight", "since") if c in positions[0]]
        parts.append(f'<details class="card"><summary>Positions at the end ({len(positions)})</summary>'
                     + _table(cols, [[p.get(c) for c in cols] for p in positions]) + '</details>')
    if fills:
        cols = [c for c in ("day", "symbol", "quantity", "price", "fee", "tag") if c in fills[0]]
        last = fills[-LAST_FILLS:]
        total = len(fills) if total_fills is None else total_fills
        parts.append(f'<details class="card"><summary>Fills: the last {len(last)} of {total}</summary>'
                     + _table(cols, [[f.get(c) for c in cols] for f in last]) + '</details>')
    parts.append('<section class="card"><h2>What the numbers mean</h2><div class="glossary">'
                 + ''.join(f'<p><b>{_e(k)}</b><br>{_e(v)}</p>' for k, v in GLOSSARY.items()) + '</div></section>')
    parts.append(extra)
    if charts:
        # Run names/chart labels are data, never executable HTML or JavaScript.
        payload = json.dumps({"charts": charts, "year": latest, "colors": COLORS}, allow_nan=False, separators=(",", ":"))
        payload = payload.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")
        parts.append(f'<script type="application/json" id="report-data">{payload}</script><script>{report_assets.JS}</script>')
    return (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1"><title>{_e(title)}</title>'
            f'<style>{report_assets.CSS}</style></head><body class={"ok" if ok else "failed"}><main>{"".join(parts)}'
            f'<footer>Written by QuantLab ({_e(by)}). {_e(footer)}<br>'
            'Works offline. No external scripts, fonts or network requests.</footer></main></body></html>')


COLORS = ("#2264d1", "#64748b", "#b7541c")
METRIC_HELP = {
    "Total Return": "Change in starting money over the whole run.",
    "Annual Return": "Growth rate scaled to a full year.",
    "Sharpe Ratio": "Return relative to variability; zero risk-free rate.",
    "Max Drawdown": "Largest fall from a previous peak.",
    "Benchmark Annual Return": "Benchmark growth rate scaled to a full year.",
    "Excess Annual Return": "Strategy minus benchmark, in percentage points.",
    "Max Exposure": "Largest share of equity invested in holdings.",
    "Max Gross Exposure": "Largest long plus short value, as a share of equity.",
}
GLOSSARY = {
    "Total vs annual return": "Total return is the change over the actual dates. Annual return scales that growth to a year; "
                              "a short run’s annualized number is not a return earned over a full year.",
    "Benchmark": "The reference investment chosen by the strategy. Its curve includes dividends; unlike the strategy, "
                 "the benchmark curve does not simulate orders or trading costs.",
    "Sharpe and volatility": "Sharpe compares the average daily return with its variability, scaled to a year with a zero "
                             "risk-free rate. Volatility measures that variability; it is not a maximum possible loss.",
    "Exposure and cash": "Exposure is holdings divided by total equity after the close. 100% means fully invested; "
                         "above 100% means net holdings exceed equity. Days With Negative Cash counts closes with cash below zero.",
    "Trading costs": "Fees are commissions. Slippage is already included in fill prices and is not added to the Fees number.",
    "Drawdown": "A fall from a previous portfolio peak, not a fall from the initial deposit. The worst drawdown is the "
                "largest such loss; a return alone does not tell you how hard the investment was to hold.",
}


def _clean_series(series: dict, names: tuple) -> dict:
    out = {}
    for name in names:
        points = []
        for day, value in series.get(name) or []:
            if value is None:
                continue
            value = float(value)
            if math.isfinite(value):
                points.append((str(day), value))
        if points:
            out[name] = sorted(points)
    return out


def _legend(series: dict) -> str:
    return '<div class="legend">' + ''.join(
        f'<span style="--c:{COLORS[i % len(COLORS)]}">{_e(name)}</span>' for i, name in enumerate(series)) + '</div>'


def _chart(series: dict, names: tuple, floor_zero: bool = False, *, money: bool = False, title: str | None = None) -> str:
    """Static offline fallback with labeled dollar/percentage grid and an accessible title."""
    lines = _clean_series(series, names)
    if not lines:
        return ""
    scale = 10000 if money else 1
    values = [v * scale for pts in lines.values() for _, v in pts] + ([0.0] if floor_zero else [])
    lo, hi = min(values), max(values)
    pad = max((hi - lo) * 0.08, 50 if money else 0.01)
    lo, hi = lo - pad, hi + pad
    days = sorted({d for pts in lines.values() for d, _ in pts})
    xi = {d: i for i, d in enumerate(days)}
    left, right, top, bottom = 82, W - 28, 24, H - 45

    def x(d):
        return left + (right - left) * xi[d] / max(1, len(days) - 1)

    def y(v):
        return bottom - (bottom - top) * (v - lo) / (hi - lo)

    def label(v):
        return f"${v:,.0f}" if money else f"{v:.1%}"

    title = title or ("Growth of $10,000" if money else "Drawdown from the previous peak (%)")
    svg = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{_e(title)}"><title>{_e(title)}</title>']
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        svg.extend([f'<line x1="{left}" x2="{right}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>',
                    f'<text x="{left - 12}" y="{y(v) + 4:.1f}" text-anchor="end">{label(v)}</text>'])
    for i in sorted({round((len(days) - 1) * j / 4) for j in range(5)}):
        anchor = "start" if i == 0 else "end" if i == len(days) - 1 else "middle"
        svg.append(f'<text x="{x(days[i]):.1f}" y="{H - 15}" text-anchor="{anchor}">{_e(days[i])}</text>')
    for i, (name, pts) in enumerate(lines.items()):
        path = " ".join(f"{x(d):.1f},{y(v * scale):.1f}" for d, v in pts)
        svg.append(f'<polyline points="{path}" fill="none" stroke="{COLORS[i % len(COLORS)]}" stroke-width="2.3">'
                   f'<title>{_e(name)}: {label(pts[-1][1] * scale)} on {_e(pts[-1][0])}</title></polyline>')
    return "".join(svg) + "</svg>"


def _annual_returns(equity: dict) -> str:
    """Display calendar-year endpoint returns from the saved normalized chart, without rerunning metrics or trades."""
    years = sorted({d[:4] for pts in equity.values() for d, _ in pts})
    rows, values = [], []
    for year in years:
        row = [year]
        for points in equity.values():
            inside = [(d, v) for d, v in points if d[:4] == year]
            before = [v for d, v in points if d[:4] < year]
            base = before[-1] if before else 1.0
            value = inside[-1][1] / base - 1 if inside and base > 0 else None
            row.append("—" if value is None else f"{value:+.2%}")
            values.append((year, len(row) - 2, value))
        rows.append(row)
    present = [v for _, _, v in values if v is not None]
    if not present:
        return ""
    lo, hi = min(0, *present) - 0.04, max(0, *present) + 0.04
    left, right, top, bottom = 82, W - 28, 24, H - 45

    def y(v):
        return bottom - (bottom - top) * (v - lo) / (hi - lo)

    slot = (right - left) / len(years)
    width = min(65, slot * .7 / len(equity))
    svg = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Calendar-year returns"><title>Calendar-year returns</title>']
    for i in range(5):
        v = lo + (hi - lo) * i / 4
        svg.append(f'<line x1="{left}" x2="{right}" y1="{y(v):.1f}" y2="{y(v):.1f}" class="grid"/>'
                   f'<text x="{left - 12}" y="{y(v) + 4:.1f}" text-anchor="end">{v:.0%}</text>')
    svg.append(f'<line x1="{left}" x2="{right}" y1="{y(0):.1f}" y2="{y(0):.1f}" class="zero"/>')
    names = list(equity)
    for year, i, v in values:
        if v is None:
            continue
        center = left + (years.index(year) + .5) * slot
        x = center + (i - len(equity) / 2) * width
        svg.append(f'<rect x="{x:.1f}" y="{min(y(v), y(0)):.1f}" width="{max(1, width - 2):.1f}" '
                   f'height="{max(1, abs(y(v) - y(0))):.1f}" fill="{COLORS[i % len(COLORS)]}" tabindex="0">'
                   f'<title>{_e(year)} · {_e(names[i])}: {v:+.2%}</title></rect>')
    for i, year in enumerate(years):
        svg.append(f'<text x="{left + (i + .5) * slot:.1f}" y="{H - 15}" text-anchor="middle">{_e(year)}</text>')
    return ('<section class="card"><h2>Which years helped or hurt?</h2><p>Calendar-year total returns across the full run. '
            'The first and last years may be partial years; use the run dates above. Each year includes its first trading day’s '
            'move from the preceding year-end where available. Hover a bar for its value.</p>' + _legend(equity)
            + '<div class="chart">' + ''.join(svg) + '</svg></div><details><summary>Yearly values</summary>'
            + _table(["Year", *names], rows) + '</details></section>')


def _side_pnl(rows: list[dict]) -> dict:
    """For a run that held a short (equity.csv has long_pnl): each side's profit since the start, a share of the starting cash."""
    if not rows or "long_pnl" not in rows[0]:
        return {}
    first = rows[0]
    start = float(first["equity"]) - sum(float(first[c]) for c in ("long_pnl", "short_pnl", "interest_pnl"))
    if not start > 0:
        return {}
    out = {"Long": [], "Short": [], "Interest": []}
    for row in rows:
        for name, col in (("Long", "long_pnl"), ("Short", "short_pnl"), ("Interest", "interest_pnl")):
            v = float(row[col]) / start
            if math.isfinite(v):
                out[name].append((row["day"], v))
    return out


def _exposure(rows: list[dict]) -> dict:
    """Net exposure; for a run that held a short (equity.csv has long and short), gross, long and short instead."""
    sides = bool(rows) and "short" in rows[0]
    out = {"Gross": [], "Long": [], "Short": []} if sides else {"Strategy": []}
    for row in rows:
        equity = float(row["equity"])
        if equity <= 0:
            continue
        if sides:
            long, short = float(row["long"]) / equity, -float(row["short"]) / equity
            if math.isfinite(long) and math.isfinite(short):
                for name, v in (("Gross", long + short), ("Long", long), ("Short", short)):
                    out[name].append((row["day"], v))
        else:
            value = float(row["holdings"]) / equity
            if math.isfinite(value):
                out["Strategy"].append((row["day"], value))
    return out if any(out.values()) else {}


def _evaluation(evaluation) -> str:
    if not isinstance(evaluation, dict) or not evaluation.get("summary"):
        return ""
    summary = evaluation["summary"]
    values = [("Horizon (months)", evaluation.get("horizon")),
              ("Hit-rate edge over the stock-pool base rate (percentage points)", summary.get("main")),
              ("Main t-statistic", summary.get("main_t")), ("Coverage (%)", summary.get("coverage")),
              ("Ruler result", "Passed" if summary.get("passed") else "Did not pass")]
    return ('<section class="card"><h2>Did the stock picks pass the ruler?</h2>'
            '<p>This is separate from trading return. The base rate is the share of the whole stock pool that beat the '
            'benchmark over the following horizon. The edge compares the highest-scored grade with that base rate, '
            'averaged across rating dates. A +0.5 percentage-point edge is not a +0.5% trading return. '
            'This evaluation covers its saved rating dates, not just the chart’s latest-year view.</p>'
            + _table(["Evaluation metric", "Saved value"], values) + '</section>')


def _table(header: list, rows: list) -> str:
    head = "".join(f"<th>{_e(h)}</th>" for h in header) if any(header) else ""
    body = "".join("<tr>" + "".join(f"<td>{_e(_fmt(v))}</td>" for v in r) + "</tr>" for r in rows)
    return f"<table>{f'<tr>{head}</tr>' if head else ''}{body}</table>"


def _fmt(v) -> str:
    if isinstance(v, float):
        return f"{v:,.4f}".rstrip("0").rstrip(".")
    try:
        f = float(v)
    except (TypeError, ValueError):
        return "" if v is None else str(v)
    return str(v) if "." not in str(v) else f"{f:,.4f}".rstrip("0").rstrip(".")


def _series(path: Path) -> dict:
    return (_json(path) or {}).get("series") or {}


def _json(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _csv(path: Path) -> list[dict]:
    try:
        with path.open(encoding="utf-8", newline="") as f:
            return list(csv.DictReader(f))
    except OSError:
        return []


def _e(v) -> str:
    return html.escape(str(v))
