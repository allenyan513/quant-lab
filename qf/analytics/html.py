"""A run's report as one self-contained HTML file (runs/<id>/report.html).

The Markdown report's sections, plus charts: growth of $1 and drawdown,
rolling 12-month active return, active style exposures and active sector
weights over time. Charts are inline SVG with a small script for the
hover readout, so the file opens anywhere, offline; every chart has its
numbers in a table underneath.
"""

from __future__ import annotations

import html as H
import json
import re

import numpy as np
import pandas as pd

SERIES = ["var(--s1)", "var(--s2)", "var(--s3)"]
W, HGT, ML, MR, MT, MB = 720, 240, 56, 110, 12, 28


def render(run) -> str:
    md = run.report()
    sections = re.split(r"(?m)^(?=## )", md)
    charts = _charts(run)
    body = []
    for sec in sections:
        title = sec.splitlines()[0][3:].strip() if sec.startswith("## ") else ""
        body.append(_markdown(sec))
        for key, chart in charts.items():
            if title.startswith(key):
                body.append(chart)
    name = H.escape(run.config["strategy"]["name"])
    return (f"<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
            f"<title>{name} report</title><style>{CSS}</style></head><body><main>"
            + "\n".join(body) + f"</main><div id='tip' role='tooltip' hidden></div><script>{JS}</script></body></html>")


# -- charts -------------------------------------------------------------------
def _charts(run) -> dict[str, str]:
    m = run.monthly
    out = {}
    growth = (1 + m.fillna(0)).cumprod()
    growth = pd.concat([pd.DataFrame(1.0, index=[m.index[0] - 1], columns=m.columns), growth])
    dd = growth["strategy"] / growth["strategy"].cummax() - 1
    out["Returns"] = (_line({c: growth[c] for c in growth.columns}, "Growth of $1, net of the strategy's costs",
                            lambda v: f"${v:.2f}")
                      + _line({"strategy": dd}, "Strategy drawdown from its peak", _pct, zero=True))
    a = getattr(run, "analysis", None) or {}
    r = a.get("rolling")
    if r is not None:
        cols = [c for c in r.columns if c.startswith("active vs")]
        rr = r[cols].dropna(how="all")
        if not rr.empty:
            out["Rolling 12 months"] = _line({c.replace("active vs ", ""): rr[c] for c in cols},
                                             "Trailing 12-month return minus each benchmark's", _pct, zero=True)
    if "styles_active" in a:
        st = a["styles_active"].copy()
        st.index = pd.DatetimeIndex(st.index).to_period("M")
        multiples = "".join(_line({k: st[k]}, k, lambda v: f"{v:+.2f}", zero=True, small=True) for k in st.columns)
        out["Exposures"] = (f"<h3>Active style exposure at each decision (z-score)</h3>"
                            f"<div class='multiples'>{multiples}</div>"
                            + _heatmap(a["sectors_active"], "Active sector weight at each decision"))
    return out


def _ticks(lo: float, hi: float, n: int = 4) -> list[float]:
    if not np.isfinite(lo) or not np.isfinite(hi) or lo == hi:
        lo, hi = (lo - 1, hi + 1) if np.isfinite(lo) else (0, 1)
    step = 10 ** np.floor(np.log10((hi - lo) / n))
    for f in (1, 2, 2.5, 5, 10):
        if (hi - lo) / (step * f) <= n:
            step *= f
            break
    return [0.0 if abs(t) < step * 1e-9 else float(t) for t in np.arange(np.floor(lo / step) * step, hi + step * 0.5, step)]


def _line(series: dict[str, pd.Series], title: str, fmt, zero: bool = False, small: bool = False) -> str:
    df = pd.DataFrame(series)
    labels = [str(i) for i in df.index]
    w, h = (340, 150) if small else (W, HGT)
    mr = 16 if small or len(series) == 1 else MR
    vals = df.to_numpy(dtype=float)
    lo, hi = np.nanmin(vals), np.nanmax(vals)
    if zero:
        lo, hi = min(lo, 0), max(hi, 0)
    ticks = _ticks(lo, hi, 3 if small else 4)
    lo, hi = min(lo, ticks[0]), max(hi, ticks[-1])
    n = len(df)
    x = lambda i: ML + (w - ML - mr) * (i / max(n - 1, 1))
    y = lambda v: MT + (h - MT - MB) * (1 - (v - lo) / (hi - lo))
    svg = [f"<svg viewBox='0 0 {w} {h}' role='img' aria-label='{H.escape(title)}'>"]
    for t in ticks:
        cls = "base" if zero and abs(t) < 1e-12 else "grid"
        svg.append(f"<line class='{cls}' x1='{ML}' x2='{w - mr}' y1='{y(t):.1f}' y2='{y(t):.1f}'/>"
                   f"<text class='tick' x='{ML - 6}' y='{y(t) + 4:.1f}' text-anchor='end'>{H.escape(fmt(t))}</text>")
    years = [i for i, l in enumerate(labels) if l.endswith("-01")] or [0]
    step = max(1, int(np.ceil(len(years) / (3 if small else 8))))
    for i in years[::step]:
        svg.append(f"<text class='tick' x='{x(i):.1f}' y='{h - 8}' text-anchor='middle'>{labels[i][:4]}</text>")
    data = []
    for j, (name, s) in enumerate(df.items()):
        color = SERIES[j % len(SERIES)]
        pts = [f"{x(i):.1f},{y(v):.1f}" for i, v in enumerate(s.to_numpy(dtype=float)) if np.isfinite(v)]
        svg.append(f"<polyline class='line' style='stroke:{color}' points='{' '.join(pts)}'/>")
        last = s.last_valid_index()
        if len(series) > 1 and last is not None:
            i = df.index.get_loc(last)
            svg.append(f"<text class='label' x='{x(i) + 6:.1f}' y='{y(s[last]) + 4:.1f}'>{H.escape(str(name))}</text>")
        data.append({"name": str(name), "color": color,
                     "values": [None if not np.isfinite(v) else fmt(v) for v in s.to_numpy(dtype=float)]})
    svg.append(f"<line class='cross' x1='0' x2='0' y1='{MT}' y2='{h - MB}' visibility='hidden'/>"
               f"<rect class='hit' x='{ML}' y='{MT}' width='{w - ML - mr}' height='{h - MT - MB}'/></svg>")
    legend = "" if len(series) == 1 else "<div class='legend'>" + "".join(
        f"<span><i style='background:{d['color']}'></i>{H.escape(d['name'])}</span>" for d in data) + "</div>"
    payload = H.escape(json.dumps({"x": labels, "series": data, "left": ML, "right": w - mr, "width": w}))
    table = _data_table(df.map(lambda v: "" if pd.isna(v) else fmt(v)))
    cls = "chart small" if small else "chart"
    return (f"<figure class='{cls}' data-chart='{payload}'><figcaption>{H.escape(title)}</figcaption>{legend}"
            + "".join(svg) + f"<details><summary>Table</summary>{table}</details></figure>")


def _heatmap(df: pd.DataFrame, title: str) -> str:
    df = df.loc[:, df.abs().mean().sort_values(ascending=False).index]
    vmax = float(df.abs().to_numpy().max()) or 1.0
    rows, cols = list(df.columns), [f"{d:%Y-%m}" for d in pd.DatetimeIndex(df.index)]
    cw, ch, left = max(4.0, (W - 170) / max(len(cols), 1)), 16, 160
    h = ch * len(rows) + 24
    svg = [f"<svg viewBox='0 0 {left + cw * len(cols) + 8:.0f} {h}' role='img' aria-label='{H.escape(title)}'>"]
    for r, sector in enumerate(rows):
        svg.append(f"<text class='tick' x='{left - 6}' y='{r * ch + 12}' text-anchor='end'>{H.escape(sector)}</text>")
        for c, day in enumerate(cols):
            v = float(df.iloc[c, r])
            color = "var(--pos)" if v >= 0 else "var(--neg)"
            tip = H.escape(f"{_pct(v)}|{sector}, {day}")
            svg.append(f"<rect class='cell' x='{left + c * cw:.1f}' y='{r * ch + 1}' width='{cw - 1:.1f}' "
                       f"height='{ch - 2}' rx='2' style='fill:{color};fill-opacity:{abs(v) / vmax:.3f}' "
                       f"data-tip='{tip}' tabindex='0'/>")
    years = [i for i, d in enumerate(cols) if d.endswith("-01")]
    for i in years:
        svg.append(f"<text class='tick' x='{left + i * cw:.1f}' y='{h - 6}'>{cols[i][:4]}</text>")
    svg.append("</svg>")
    scale = (f"<div class='legend'><span><i style='background:var(--neg)'></i>underweight</span>"
             f"<span><i style='background:var(--pos)'></i>overweight</span>"
             f"<span>full colour = {_pct(vmax)}</span></div>")
    table = _data_table(df.map(_pct).set_axis(cols))
    return (f"<figure class='chart'><figcaption>{H.escape(title)}</figcaption>{scale}" + "".join(svg)
            + f"<details><summary>Table</summary>{table}</details></figure>")


def _data_table(df: pd.DataFrame) -> str:
    head = "".join(f"<th>{H.escape(str(c))}</th>" for c in df.columns)
    body = "".join(f"<tr><th>{H.escape(str(i))}</th>" + "".join(f"<td>{H.escape(str(v))}</td>" for v in row)
                   + "</tr>" for i, row in zip(df.index, df.to_numpy()))
    return f"<div class='scroll'><table><thead><tr><th></th>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def _pct(v: float) -> str:
    if pd.isna(v):
        return ""
    return "0.0%" if abs(v) < 5e-4 else f"{v * 100:+.1f}%"


# -- Markdown (the subset report.py writes) -------------------------------------
def _inline(s: str) -> str:
    s = H.escape(s)
    s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", s)
    return re.sub(r"`(.+?)`", r"<code>\1</code>", s)


def _markdown(md: str) -> str:
    out, table, para = [], [], []

    def flush():
        if table:
            head, *rows = [[c.strip() for c in r.strip().strip("|").split("|")] for r in table
                           if not re.fullmatch(r"\|(-+\|)+", r.strip())]
            out.append("<div class='scroll'><table><thead><tr>" + "".join(f"<th>{_inline(c)}</th>" for c in head)
                       + "</tr></thead><tbody>" + "".join(
                           "<tr>" + "".join(f"<td>{_inline(c)}</td>" for c in r) + "</tr>" for r in rows)
                       + "</tbody></table></div>")
            table.clear()
        if para:
            out.append(f"<p>{_inline(' '.join(para))}</p>")
            para.clear()

    for line in md.splitlines():
        if line.startswith("|"):
            if para:
                flush()
            table.append(line)
            continue
        flush()
        if line.startswith("# "):
            out.append(f"<h1>{_inline(line[2:])}</h1>")
        elif line.startswith("## "):
            out.append(f"<h2>{_inline(line[3:])}</h2>")
        elif line.startswith("> "):
            out.append(f"<blockquote>{_inline(line[2:])}</blockquote>")
        elif line.strip():
            para.append(line.strip())
    flush()
    return "\n".join(out)


CSS = """
:root{color-scheme:light;--bg:#f9f9f7;--surface:#fcfcfb;--ink:#0b0b0b;--ink2:#52514e;--muted:#898781;
--grid:#e1e0d9;--axis:#c3c2b7;--ring:rgba(11,11,11,.10);--s1:#2a78d6;--s2:#eb6834;--s3:#1baf7a;
--pos:#2a78d6;--neg:#e34948}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){color-scheme:dark;--bg:#0d0d0d;
--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;--grid:#2c2c2a;--axis:#383835;--ring:rgba(255,255,255,.10);
--s1:#3987e5;--s2:#d95926;--s3:#199e70;--pos:#3987e5;--neg:#e66767}}
:root[data-theme="dark"]{color-scheme:dark;--bg:#0d0d0d;--surface:#1a1a19;--ink:#f0efec;--ink2:#c3c2b7;
--grid:#2c2c2a;--axis:#383835;--ring:rgba(255,255,255,.10);--s1:#3987e5;--s2:#d95926;--s3:#199e70;
--pos:#3987e5;--neg:#e66767}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:960px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0 0 16px}h2{font-size:18px;margin:32px 0 8px}h3{font-size:15px;margin:16px 0 8px}
p,blockquote{color:var(--ink2);max-width:72ch}blockquote{margin:0 0 12px;padding:8px 12px;border-left:3px solid var(--axis)}
code{font-size:13px}
.scroll{overflow-x:auto}
table{border-collapse:collapse;font-variant-numeric:tabular-nums;font-size:13px;margin:8px 0}
th,td{padding:4px 10px;border-bottom:1px solid var(--grid);text-align:right;white-space:nowrap}
th:first-child,td:first-child{text-align:left}thead th{color:var(--ink2);font-weight:600}
figure.chart{margin:16px 0;padding:12px;background:var(--surface);border-radius:8px;box-shadow:0 0 0 1px var(--ring)}
figcaption{font-weight:600;margin-bottom:4px}
svg{display:block;width:100%;height:auto;overflow:visible}
.multiples{display:grid;grid-template-columns:repeat(auto-fill,minmax(280px,1fr));gap:12px}
.multiples figure{margin:0}
.grid{stroke:var(--grid);stroke-width:1}.base{stroke:var(--axis);stroke-width:1}
.tick{fill:var(--muted);font-size:11px;font-variant-numeric:tabular-nums}
.label{fill:var(--ink2);font-size:12px}
.line{fill:none;stroke-width:2;stroke-linejoin:round;stroke-linecap:round}
.cross{stroke:var(--axis);stroke-width:1}.hit{fill:transparent;cursor:crosshair}
.cell:hover,.cell:focus{stroke:var(--ink);stroke-width:1;outline:none}
.legend{display:flex;flex-wrap:wrap;gap:4px 16px;font-size:12px;color:var(--ink2);margin:2px 0 6px}
.legend i{display:inline-block;width:14px;height:3px;border-radius:2px;vertical-align:middle;margin-right:6px}
details{margin-top:6px;font-size:13px;color:var(--ink2)}
#tip{position:fixed;pointer-events:none;background:var(--surface);color:var(--ink);font-size:12px;padding:6px 8px;
border-radius:6px;box-shadow:0 0 0 1px var(--ring),0 4px 12px rgba(0,0,0,.12);z-index:10}
#tip .k{display:inline-block;width:12px;height:2px;margin-right:6px;vertical-align:middle}
#tip .n{color:var(--ink2);margin-left:4px}#tip .x{color:var(--muted);margin-bottom:2px}
"""

JS = """
const tip=document.getElementById('tip');
function show(e,build){tip.replaceChildren();build(tip);tip.hidden=false;
  const r=tip.getBoundingClientRect();let x=e.clientX+14,y=e.clientY+14;
  if(x+r.width>innerWidth-8)x=e.clientX-r.width-14;if(y+r.height>innerHeight-8)y=e.clientY-r.height-14;
  tip.style.left=x+'px';tip.style.top=y+'px';}
function row(p,value,name,color){const d=document.createElement('div');
  if(color){const k=document.createElement('span');k.className='k';k.style.background=color;d.append(k);}
  const v=document.createElement('strong');v.textContent=value;const n=document.createElement('span');
  n.className='n';n.textContent=name;d.append(v,n);p.append(d);}
document.querySelectorAll('figure[data-chart]').forEach(fig=>{
  const c=JSON.parse(fig.dataset.chart),svg=fig.querySelector('svg'),hit=svg.querySelector('.hit'),
        cross=svg.querySelector('.cross'),n=c.x.length;
  hit.addEventListener('pointermove',e=>{const b=svg.getBoundingClientRect(),
      sx=(e.clientX-b.left)*c.width/b.width,i=Math.max(0,Math.min(n-1,Math.round((sx-c.left)/(c.right-c.left)*(n-1)))),
      px=c.left+(c.right-c.left)*i/Math.max(n-1,1);
    cross.setAttribute('x1',px);cross.setAttribute('x2',px);cross.setAttribute('visibility','visible');
    show(e,p=>{const x=document.createElement('div');x.className='x';x.textContent=c.x[i];p.append(x);
      c.series.forEach(s=>{if(s.values[i]!==null)row(p,s.values[i],s.name,s.color);});});});
  hit.addEventListener('pointerleave',()=>{tip.hidden=true;cross.setAttribute('visibility','hidden');});});
document.querySelectorAll('.cell').forEach(el=>{
  const go=e=>{const [v,name]=el.dataset.tip.split('|');show(e,p=>row(p,v,name));};
  el.addEventListener('pointermove',go);el.addEventListener('pointerleave',()=>tip.hidden=true);
  el.addEventListener('focus',()=>{const r=el.getBoundingClientRect();go({clientX:r.right,clientY:r.bottom});});
  el.addEventListener('blur',()=>tip.hidden=true);});
"""
