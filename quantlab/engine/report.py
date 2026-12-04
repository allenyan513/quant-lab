"""report.html in a backtest's run directory: one file that opens in any browser, offline, with nothing else running (2026-12-03).

    write(run_dir) -> Path        read what the run left (run.json, charts/Equity.json, charts/Drawdown.json, trades.csv,
                                  positions.json) and write <run_dir>/report.html
    write_paper(data_root, name, account) -> Path | None
                                  the same page for a paper account (quantlab/live/paper.py), in <data>/paper/<name>/report.html

What it shows: the status, window and parameters; the headline numbers; equity against the benchmark (both start at 1) and the
drawdown, drawn as inline SVG; the statistics table; the positions at the end; the last fills. No scripts, no fonts, no
network: the dashboard (./scripts/dev.sh) shows the same run with more, this is the copy that needs nothing.
Whatever is missing (a failed run, a run with no orders) is left out, never an error.
"""
from __future__ import annotations

import csv
import html
import json
from datetime import date
from pathlib import Path

HEADLINE = ("Total Return", "Annual Return", "Sharpe Ratio", "Max Drawdown", "Benchmark Annual Return", "Excess Annual Return")
LAST_FILLS = 50
W, H, PAD = 880, 260, 36          # chart size in px, padding for the axis labels


def write(run_dir: Path) -> Path:
    run_dir = Path(run_dir)
    run = _json(run_dir / "run.json") or {}
    stats = run.get("statistics") or {}
    meta = (f"{run.get('run_id', run_dir.name)} · {run.get('start', '?')} to {run.get('end', '?')}"
            + "".join(f" · {k}={v}" for k, v in (run.get("params") or {}).items()))
    positions = _json(run_dir / "positions.json")
    page = _page(f"{run.get('name', run_dir.name)}: backtest {run.get('status', '')}", run.get("status") == "completed", meta,
                 run.get("error"), stats, _series(run_dir / "charts" / "Equity.json"), _series(run_dir / "charts" / "Drawdown.json"),
                 positions if isinstance(positions, list) else [], _csv(run_dir / "trades.csv"), "ql backtest",
                 "The run folder next to this file holds every number.")
    out = run_dir / "report.html"
    out.write_text(page, encoding="utf-8")
    return out


def write_paper(data_root: Path, name: str, account: str) -> Path | None:
    """report.html of a paper account, in <data>/paper/<name>/ (quantlab/live/paper.py's files; ql paper nodes write it after
    every tick): the same page as a backtest's, from the account's index, its last day and its fills, plus its segments
    (a new one each time the code changed). None when the account has no days yet."""
    from quantlab.live import paper
    index = paper.read_days(data_root, name, account)
    accounts = paper.read_accounts(data_root, name) or {}
    acct = next((a for a in accounts.get("accounts", []) if a["id"] == account), {})
    if not index or not index.get("days"):
        return None
    last = paper.read_day(data_root, name, account, date.fromisoformat(index["days"][-1]["day"]))
    got = paper.fills(data_root, name, account, index["days"], limit=LAST_FILLS)
    fills = list(reversed(got["orders"]))                                 # oldest first, as trades.csv
    charts = index.get("charts") or {}
    segments = [[s["n"], s["start"], s.get("end") or "now", s["code"], " ".join(f"{k}={v}" for k, v in (s.get("params") or {}).items())]
                for s in acct.get("segments", [])]
    meta = (f"account {account} · since {acct.get('start', '?')} · last day {index.get('latest')} · next open {index.get('next_open')}"
            f" · starting cash ${float(acct.get('cash') or 0):,.0f}")
    extra = ("<h2>Segments (a new one when the code changed; cash and positions carry on)</h2>"
             + _table(["#", "from", "to", "code", "parameters"], segments)) if segments else ""
    out = Path(data_root) / paper.PREFIX / name / "report.html"
    page = _page(f"{name}: paper trading", acct.get("status", "running") == "running", meta, None, index.get("statistics") or {},
                 charts.get("Equity") or {}, charts.get("Drawdown") or {}, last.get("positions") or [], fills, "ql paper",
                 f"Orders waiting for the next open: {len(last.get('orders_next') or [])}. Every day is in the a*/ folders next to this file.",
                 extra, total_fills=got["total"])
    out.write_text(page, encoding="utf-8")
    return out


def _page(title: str, ok: bool, meta: str, error, stats: dict, equity: dict, drawdown: dict, positions: list, fills: list,
          by: str, footer: str, extra: str = "", total_fills: int | None = None) -> str:
    parts = [f"<h1>{_e(title)}</h1>", f"<p class=meta>{_e(meta)}</p>"]
    if error:
        parts.append(f"<p class=error>{_e(error)}</p>")
    heads = [(k, stats[k]) for k in HEADLINE if k in stats]
    if heads:
        parts.append("<div class=tiles>" + "".join(f"<div><b>{_e(v)}</b><span>{_e(k)}</span></div>" for k, v in heads) + "</div>")
    if equity.get("Strategy"):
        parts.append("<h2>Equity (both start at 1)</h2>" + _chart(equity, ("Strategy", "Benchmark")))
    if drawdown:
        parts.append("<h2>Drawdown</h2>" + _chart(drawdown, tuple(drawdown)[:1], floor_zero=True))
    if stats:
        parts.append("<h2>Statistics</h2>" + _table(["", ""], list(stats.items())))
    if positions:
        cols = [c for c in ("symbol", "quantity", "price", "value", "weight", "since") if c in positions[0]]
        parts.append(f"<h2>Positions at the end ({len(positions)})</h2>" + _table(cols, [[p.get(c) for c in cols] for p in positions]))
    if fills:
        cols = [c for c in ("day", "symbol", "quantity", "price", "fee", "tag") if c in fills[0]]
        last = fills[-LAST_FILLS:]
        total = len(fills) if total_fills is None else total_fills
        parts.append(f"<h2>Fills: the last {len(last)} of {total}</h2>" + _table(cols, [[f.get(c) for c in cols] for f in last]))
    parts.append(extra)
    return (f"<!DOCTYPE html><html lang=en><head><meta charset=utf-8><title>{_e(title)}</title><style>{CSS}</style></head>"
            f"<body class={'ok' if ok else 'failed'}>{''.join(parts)}"
            f"<p class=meta>Written by QuantLab ({_e(by)}). {_e(footer)}</p></body></html>")


def _chart(series: dict, names: tuple, floor_zero: bool = False) -> str:
    """A line per series, shared y axis, first and last date under it, min and max beside it. SVG, no scripts."""
    lines = {n: [(d, float(v)) for d, v in series.get(n) or [] if v is not None] for n in names}
    lines = {n: pts for n, pts in lines.items() if len(pts) > 1}
    if not lines:
        return ""
    values = [v for pts in lines.values() for _, v in pts] + ([0.0] if floor_zero else [])
    lo, hi = min(values), max(values)
    hi = hi if hi > lo else lo + 1
    days = sorted({d for pts in lines.values() for d, _ in pts})
    xi = {d: i for i, d in enumerate(days)}

    def x(d):
        return PAD + (W - 2 * PAD) * xi[d] / max(1, len(days) - 1)

    def y(v):
        return H - PAD + (v - lo) / (hi - lo) * (2 * PAD - H)

    colors = {0: "#1f6feb", 1: "#8b949e"}
    svg = [f'<svg viewBox="0 0 {W} {H}" width="100%" role="img">',
           f'<line x1={PAD} y1={H - PAD} x2={W - PAD} y2={H - PAD} class=axis />',
           f'<text x={PAD} y={H - 10}>{_e(days[0])}</text><text x={W - PAD} y={H - 10} text-anchor=end>{_e(days[-1])}</text>',
           f'<text x=4 y={y(hi) + 4:.1f}>{hi:.2f}</text><text x=4 y={y(lo) + 4:.1f}>{lo:.2f}</text>']
    for i, (n, pts) in enumerate(lines.items()):
        path = " ".join(f"{x(d):.1f},{y(v):.1f}" for d, v in pts)
        svg.append(f'<polyline points="{path}" fill=none stroke="{colors.get(i, "#d29922")}" stroke-width=1.5 />')
        svg.append(f'<text x={W - PAD - 4} y={18 + 16 * i} text-anchor=end fill="{colors.get(i, "#d29922")}">{_e(n)} '
                   f'{pts[-1][1]:.2f}</text>')
    return "".join(svg) + "</svg>"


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


CSS = """
body{font:14px/1.45 -apple-system,Segoe UI,Helvetica,Arial,sans-serif;color:#1f2328;max-width:920px;margin:32px auto;padding:0 16px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:15px;margin:28px 0 8px}
.meta{color:#656d76;font-size:12px}.error{background:#ffebe9;border:1px solid #ff8182;padding:8px 12px;border-radius:6px}
.failed h1{color:#cf222e}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(130px,1fr));gap:8px;margin:16px 0}
.tiles div{border:1px solid #d0d7de;border-radius:6px;padding:10px}.tiles b{display:block;font-size:18px}
.tiles span{color:#656d76;font-size:12px}
svg text{font-size:11px;fill:#656d76}.axis{stroke:#d0d7de}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
td,th{border-bottom:1px solid #eaeef2;padding:3px 8px;text-align:right}td:first-child,th:first-child{text-align:left}
th{color:#656d76;font-weight:600}
"""
