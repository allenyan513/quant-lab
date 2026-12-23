"""The page the data node serves beside its API (Allen 2026-12-22): its state, the review of the suspect values the updates
left out, its log. The first part of the management page; starting and stopping live nodes comes next.

    node(view)      the whole page
    top(view)       the head, a banner when something is said, five figures: asked again by the page every REFRESH seconds
    bottom(view)    the log and the node's facts: the same

The review itself is drawn in the browser (assets/data_node.js) from GET /review, because a person picks items, types a
note and judges without the page reloading under them. Everything drawn here that comes from a file is escaped. The look
is the live node's (assets/node.css, SweetValueLab's "Terminal"); the layout is the approved mockup, the Design canvas
"QuantLab data node page".
"""
from __future__ import annotations

from datetime import datetime

from quantlab.core import NY

from . import data_node
from . import node as live
from .page import e, facts, kpi, money, panel, pct, ph, pill, shell, table, tone
from .view import WAITING

REFRESH = 30                # seconds between two looks at the node's state


def _state(v: dict) -> tuple[str, str]:
    """(the word on the pill, its class)."""
    if v["status"] != data_node.RUNNING:
        return v["status"], "pill-warn" if v["status"] == data_node.CRASHED else ""
    if v["doing"]:
        return ("first load" if v["doing"] == "first load" else "updating"), "pill-accent"
    return ("behind", "pill-warn") if v["waiting"] else (v["status"], "pill-up")


def _ny(stamp: str | None) -> str:
    """An ISO time as New York's wall clock, to the minute."""
    if not stamp:
        return ""
    return datetime.fromisoformat(stamp.replace("Z", "+00:00")).astimezone(NY).strftime("%Y-%m-%d %H:%M")


def top(v: dict) -> str:
    word, kind = _state(v)
    running = v["status"] == data_node.RUNNING
    meta = ("on this machine · the only container that writes the data · "
            + (f"next update from {data_node.UPDATE_AT:%H:%M} New York" if running else "not running: uv run ql data node start"))
    out = (f'<div class="head" id="state" data-busy="{1 if v["doing"] or not running else 0}"><h1>Data node</h1>{pill(word, kind)}'
           f'<span class="head-meta">{e(meta)}</span></div>')
    if running and v["doing"]:
        last = v["log"][-1].split("  ", 1)[-1] if v["log"] else ""
        out += (f'<div class="banner banner-warn"><b>The data node is writing the data ({e(v["doing"])})</b>'
                f'<span>You can read the queue. A verdict cannot be recorded until it has finished; the buttons come back by '
                f'themselves.{" Last line of its log: " + e(last) if last else ""}</span></div>')
    elif running and v["waiting"]:
        out += (f'<div class="banner banner-down"><b>The data is not where it should be ({e(v["due"])} is due)</b>'
                f'<span>{e(v["waiting"])}</span></div>')
    c = v["counts"]
    waiting = (c["left_out"] + c["splits_out"] + c["unjudged"]) if c else None
    checks = v["checks"]
    if checks is None:
        check = kpi("Checks, last update", "—", "run at every update")
    elif checks["failed"]:
        check = kpi("Checks, last update", f"{len(checks['failed'])} failed", ", ".join(checks["failed"]), "c-down")
    else:
        warned = checks["warnings"]
        check = kpi("Checks, last update", "all passed", f"{len(warned)} warning{'s' * (len(warned) != 1)}: {', '.join(warned)}" if warned else checks["day"], "c-up")
    cells = (kpi("Data through", v["through"] or "—", f"written {_ny(v['data_made_at'])} New York" if v["data_made_at"] else "no data yet")
             + kpi("Doing", (v["doing"] or "nothing due") if running else "—", f"{v['due']} is due" if v["through"] != v["due"] else "up to date")
             + kpi("Left out, not judged", f"{waiting:,}" if waiting is not None else "—",
                   f"{c['high']:,} high · {c['medium']:,} medium · {c['low']:,} low" if c else "")
             + kpi("Judged, waiting for the next update", f"{v['judged_waiting']:,}", "take effect at the next update")
             + check)
    return out + panel(f'<div class="kstrip">{cells}</div>')


PILLS = {live.RUNNING: "pill-up", WAITING: "pill-warn", live.CRASHED: "pill-warn", live.FAILED: "pill-down"}


def nodes(v: dict) -> str:
    """The live nodes on this machine, shown only: starting and stopping one stays on the command line."""
    rows, on = [], [n for n in v["live_nodes"] if n["status"] in (live.RUNNING, WAITING)]
    for n in v["live_nodes"]:
        now = e(n["now"]) + (f' <span class="num">{e(n["command"])}</span>' if n["command"] else "")
        link = f'<a href="http://127.0.0.1:{n["port"]}/">Its page :{n["port"]} ↗</a>' if n["port"] else '<span class="c-muted">no page</span>'
        orders = "—" if n["orders"] is None else f"{n['orders']} order{'s' * (n['orders'] != 1)}"
        rows.append([n["name"], (pill(n["broker"]), None), (pill(n["status"], PILLS.get(n["status"], "")), None), n["latest"] or "—",
                     money(n["equity"]), (pct(n["return"]), tone(n["return"])), orders, (now, None), (link, None)])
    money_on = [f"{label} {money(sum(n['equity'] or 0 for n in v['live_nodes'] if n['broker'] == b))}"
                for b, label in ((live.SIM, "simulated"), (live.IBKR, "IBKR paper")) if any(n["broker"] == b for n in v["live_nodes"])]
    count = len(v["live_nodes"])
    right = " · ".join([f"{count} node{'s' * (count != 1)}", *([f"{len(on)} running", *money_on] if count else [])])
    head = [("Strategy", True), ("Broker", True), ("State", True), ("Traded through", True), ("Equity", False), ("Return", False),
            ("Next open", False), ("Now", True), ("", True)]
    body = table(head, rows, "")
    if not rows:
        body = ('<div class="empty">No live node on this machine yet. Start one from the command line: '
                '<span class="num">uv run ql live start &lt;name&gt;</span> (a strategy under strategies/). It trades on '
                'simulated money and shows up here.</div>')
    else:
        body += ('<div class="foot-note">This page only shows the nodes. Start and stop one from the command line: '
                 '<span class="num">uv run ql live start &lt;name&gt;</span>, <span class="num">uv run ql live stop &lt;name&gt;</span>.</div>')
    return f'<section class="panel nodes" aria-label="Live nodes">{ph("Live nodes", right)}{body}</section>'


def bottom(v: dict) -> str:
    log = ('<div class="log">' + "".join(f"<div>{e(line)}</div>" for line in v["log"]) + "</div>") if v["log"] else '<div class="empty">The log is empty.</div>'
    rows = [("Container", "ql-data"), ("Running since", _ny(v["started_at"]) or "—"), ("Data version", v["data_version"] or "—"),
            ("History", f"{v['history_from']} to {v['through']}" if v["history_from"] else "—"),
            ("Verdicts are recorded as", v["by"] or "nobody: set git user.name, start again"),
            ("This page", f"127.0.0.1:{v['port']}, no sign-in" if v["port"] else "this machine only, no sign-in")]
    return (f'<div class="work"><div class="work-main">{panel(ph("Log", "node/node.log · UTC") + log)}</div>'
            f'<aside class="work-rail">{panel(ph("This node") + facts(rows))}</aside></div>')


REVIEW = """<div class="work" id="review">
<section class="panel" id="queue" aria-label="Review queue"><div class="empty">Reading the queue ...</div></section>
<section class="panel review-item" id="item" aria-live="polite"></section>
</div>
<noscript><div class="banner"><b>The review needs JavaScript</b><span>Without it: uv run ql data review</span></div></noscript>"""


def node(v: dict) -> str:
    """The data node's page. v: data_api.view."""
    body = f'<div id="top" class="part">{top(v)}</div><div id="nodes" class="part">{nodes(v)}</div>{REVIEW}<div id="bottom" class="part">{bottom(v)}</div>'
    script = f'<script>window.QL_REFRESH = {REFRESH};</script><script src="/assets/data_node.js"></script>'
    return shell("Data node · QuantLab", "Data node", body, script, refresh=None)
