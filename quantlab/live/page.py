"""The pages a live node serves beside its API (Allen 2026-12-22): HTML drawn here from view.py's data, with no script to
build and nothing fetched from the internet (the fonts and the stylesheet are in assets/).

    node(view, nodes, here, host)    one node: the strip of all nodes, its state, six figures, equity against the benchmark,
                                     positions / the next open's orders / fills / days / log, and a rail (what happens next,
                                     the node, on IBKR what IBKR has, the segments)
    nodes(rows, here, host)          every node on this laptop in one table

Read-only, like the API: nothing here starts, stops or trades. The look is SweetValueLab's "Terminal" design system
(assets/node.css); the layout is the approved mockup, the Design canvas "QuantLab live node page". Every value that comes
from a file is escaped.
"""
from __future__ import annotations

from datetime import UTC, datetime
from html import escape

from . import node as node_mod
from . import trade, view

MINUS = "−"
REFRESH = 60                # seconds between two reloads of a page
STATUS = {node_mod.RUNNING: ("pill-up", "dot-up"), view.WAITING: ("pill-warn", "dot-warn"), node_mod.FAILED: ("pill-down", "dot-down"),
          node_mod.CRASHED: ("pill-warn", "dot-warn"), node_mod.STOPPED: ("", ""), node_mod.NEVER: ("", "")}
TABS = (("positions", "Positions"), ("orders", "Next open"), ("fills", "Fills"), ("days", "Days"), ("log", "Log"))
SCRIPT = """<script>
(function () {
  var tabs = Array.prototype.slice.call(document.querySelectorAll('[role=tab]'));
  if (!tabs.length) return;
  function show(id) {
    tabs.forEach(function (t) {
      var on = t.dataset.tab === id;
      t.setAttribute('aria-current', on ? 'page' : 'false');
      document.getElementById('tab-' + t.dataset.tab).hidden = !on;
    });
    history.replaceState(null, '', '#' + id);
  }
  tabs.forEach(function (t) { t.addEventListener('click', function () { show(t.dataset.tab); }); });
  var asked = location.hash.slice(1);
  show(tabs.some(function (t) { return t.dataset.tab === asked; }) ? asked : 'orders');
})();
</script>"""


# -- Words and figures --

def e(v) -> str:
    return escape("" if v is None else str(v))


def money(v, cents: bool = False) -> str:
    if v is None:
        return "—"
    return f"{MINUS if v < 0 else ''}${abs(v):,.2f}" if cents else f"{MINUS if v < 0 else ''}${abs(v):,.0f}"


def signed_money(v) -> str:
    return "—" if v is None else f"{'+' if v > 0 else MINUS if v < 0 else ''}${abs(v):,.0f}"


def pct(v, digits: int = 2) -> str:
    return "—" if v is None else f"{'+' if v > 0 else MINUS if v < 0 else ''}{abs(v) * 100:.{digits}f}%"


def shares(v) -> str:
    return "—" if v is None else f"{abs(v):,.0f}" if float(v).is_integer() else f"{abs(v):,.4f}"


def tone(v) -> str:
    return "" if not v else "c-up" if v > 0 else "c-down"


def ago(stamp: str | None, now: datetime) -> str:
    """"4 min ago" for a UTC time as a node writes it; "—" for none."""
    if not stamp:
        return "—"
    seconds = max(0, (now - datetime.strptime(stamp, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)).total_seconds())
    if seconds < 90:
        return "just now"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min ago"
    return f"{seconds / 3600:.0f} hours ago" if seconds < 172800 else f"{seconds / 86400:.0f} days ago"


def mask(account: str | None) -> str:
    """An IBKR account as DU•••42: the page can be on a shared screen."""
    account = account or ""
    return f"{account[:2]}{'•' * max(0, len(account) - 4)}{account[-2:]}" if len(account) > 4 else account or "—"


# -- Pieces --

def pill(text: str, kind: str = "") -> str:
    return f'<span class="pill {kind}">{e(text)}</span>'


def panel(inner: str) -> str:
    return f'<section class="panel">{inner}</section>'


def ph(title: str, right: str = "") -> str:
    return f'<div class="ph"><h2>{e(title)}</h2><span class="grow"></span><span class="num">{e(right)}</span></div>'


def kpi(label: str, value: str, sub: str = "", kind: str = "") -> str:
    return (f'<div class="kcell"><div class="kcell-l">{e(label)}</div><div class="kcell-v {kind}">{e(value)}</div>'
            f'<div class="kcell-s">{e(sub)}</div></div>')


def facts(rows: list[tuple[str, str]]) -> str:
    return '<div class="facts">' + "".join(f"<div><span>{e(k)}</span><b>{e(v)}</b></div>" for k, v in rows) + "</div>"


def table(head: list[tuple[str, bool]], rows: list[list], empty: str) -> str:
    """head: (title, left-aligned). A cell is text, or (text, css class), or (html, None) for markup made here. The first
    cell names its row."""
    if not rows:
        return f'<div class="empty">{e(empty)}</div>'
    th = "".join(f'<th scope="col"{" class=\"l\"" if left else ""}>{e(title)}</th>' for title, left in head)
    body = ""
    for r in rows:
        cells = ""
        for i, c in enumerate(r):
            text, kind = c if isinstance(c, tuple) else (c, "")
            inner = text if kind is None else e(text)
            css = " ".join(x for x in ("l" if head[i][1] else "", kind or "") if x)
            tag = 'th scope="row"' if i == 0 else "td"
            cells += f'<{tag}{f" class=\"{css}\"" if css else ""}>{inner}</{tag.split()[0]}>'
        body += f"<tr>{cells}</tr>"
    return f'<div class="x-scroll"><table class="t"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table></div>'


def url(row: dict, here: tuple[str, str], host: str) -> str:
    """Where a node's page is: here, on the node's own port while it runs, else shown by this node from its files."""
    if (row["name"], row["broker"]) == here:
        return "/"
    return f"http://{host}:{row['port']}/" if row.get("port") else f"/nodes/{row['name']}/{row['broker']}"


def strip(rows: list[dict], here: tuple[str, str], shown: tuple[str, str], host: str) -> str:
    chips = ""
    for r in rows:
        current = ' aria-current="page"' if (r["name"], r["broker"]) == shown else ""
        chips += (f'<a class="chip" href="{e(url(r, here, host))}"{current}><span class="dot {STATUS[r["status"]][1]}" aria-hidden="true"></span>'
                  f'<b>{e(r["name"])}</b><span class="eyebrow">{e(r["broker"])}</span><span class="num">{e(money(r["equity"]))}</span>'
                  f'<span class="num {tone(r["return"])}">{e(pct(r["return"]))}</span></a>')
    return f'<nav class="strip" aria-label="Nodes on this laptop"><span class="eyebrow">Nodes</span>{chips}</nav>'


def shell(title: str, sub: str, body: str, script: str = "") -> str:
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="refresh" content="{REFRESH}">
<title>{e(title)}</title>
<link rel="stylesheet" href="/assets/node.css">
</head>
<body>
<header class="app-bar"><div class="app-bar-in"><a class="app-word" href="/nodes">QuantLab</a><span class="app-sub">{e(sub)}</span>
<span class="grow"></span><a class="nav-link" href="/nodes">All nodes</a><a class="nav-link" href="/docs">API ↗</a></div></header>
<main>
{body}
</main>
{script}
</body>
</html>
"""


# -- One node --

def chart(curve: list[dict], name: str) -> str:
    """Equity against the benchmark from the same starting money, as an SVG drawn here."""
    if len(curve) < 2:
        return '<div class="empty">The curve starts with the account\'s first trading day.</div>'
    width, height, left, top, bottom, right = 820, 250, 92, 14, 30, 16
    values = [p["equity"] for p in curve] + [p["benchmark"] for p in curve if p["benchmark"] is not None]
    lo, hi = min(values), max(values)
    pad = (hi - lo) * 0.12 or abs(hi) * 0.001 or 1.0
    lo, hi = lo - pad, hi + pad
    last = len(curve) - 1

    def x(i: int) -> float:
        return left + i * (width - left - right) / last

    def y(v: float) -> float:
        return top + (hi - v) / (hi - lo) * (height - top - bottom)

    def line(key: str) -> str:
        pts = [(i, p[key]) for i, p in enumerate(curve) if p[key] is not None]
        return " ".join(f"{'M' if n == 0 else 'L'}{x(i):.1f},{y(v):.1f}" for n, (i, v) in enumerate(pts))

    grid = ""
    for k in range(4):
        v = lo + (hi - lo) * (k + 0.5) / 4
        grid += (f'<line x1="{left}" x2="{width - right}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="#eef2f8"/>'
                 f'<text x="{left - 10}" y="{y(v) + 4:.1f}" text-anchor="end">{e(money(v))}</text>')
    step = max(1, len(curve) // 9)
    labels = "".join(f'<text x="{x(i):.1f}" y="{height - 8}" text-anchor="middle">{e(curve[i]["day"][5:])}</text>'
                     for i in range(0, len(curve), step))
    end = curve[-1]
    told = (f"Equity of {name} against SPY from the same start, {curve[0]['day']} to {end['day']}: the account ends at "
            f"{money(end['equity'])}" + (f", SPY at {money(end['benchmark'])}" if end["benchmark"] is not None else ""))
    return (f'<div class="chart"><svg viewBox="0 0 {width} {height}" role="img" aria-label="{e(told)}">{grid}{labels}'
            f'<path d="{line("benchmark")}" fill="none" stroke="#98a2b3" stroke-width="1.5" stroke-dasharray="4 3"/>'
            f'<path d="{line("equity")}" fill="none" stroke="#1f5eff" stroke-width="2"/>'
            f'<circle cx="{x(last):.1f}" cy="{y(end["equity"]):.1f}" r="3.5" fill="#1f5eff"/></svg></div>'
            f'<div class="legend"><span><i aria-hidden="true"></i>{e(name)}</span><span><i class="dash" aria-hidden="true"></i>SPY, same start</span></div>')


def banner(v: dict) -> str:
    """Why the node is not simply running, with what to do; nothing while it is."""
    state, name, flag = v["state"], v["name"], node_mod.flag(v["broker"])
    start = f"uv run ql live start {name}{flag}"
    if v["status"] == view.WAITING:
        return f'<div class="banner banner-warn" role="status"><b>{e(state["waiting"])}</b><span>Nothing new is traded until the day is there; the node looks again at every wake-up. The account, positions and orders below stay as they were.</span></div>'
    if v["status"] == node_mod.FAILED:
        return (f'<div class="banner banner-down" role="status"><b>The strategy failed and the node stopped trading</b>'
                f'<span class="code">{e(state.get("failed"))}</span><span>The account is kept. Fix the strategy, then: <span class="code">{e(start)}</span></span></div>')
    if v["status"] == node_mod.CRASHED:
        return (f'<div class="banner banner-warn" role="status"><b>The node went quiet: its container is not running</b>'
                f'<span>Open Docker Desktop: Docker starts the container again and the node goes on from its account. If it does not: <span class="code">{e(start)}</span></span></div>')
    if v["status"] in (node_mod.STOPPED, node_mod.NEVER):
        return (f'<div class="banner" role="status"><b>This node is stopped</b>'
                f'<span>This page is read from its files by another node. To start it again: <span class="code">{e(start)}</span></span></div>')
    last = state.get("last_result") or {}
    if last.get("state") == "failed":
        return f'<div class="banner banner-warn" role="status"><b>The last tick did not finish</b><span>{e(last.get("detail"))}</span></div>'
    return ""


def kpis(v: dict) -> str:
    if v["equity"] is None:
        return panel('<div class="empty">No account yet: the node\'s first tick opens it.</div>')
    day, totals = v["day"], v["totals"]
    ahead = None if v["return"] is None or v["benchmark_return"] is None else (v["return"] - v["benchmark_return"]) * 100
    gap = "" if ahead is None else f"{'ahead' if ahead >= 0 else 'behind'} by {abs(ahead):.2f} pts"
    ibkr = v["broker"] == trade.IBKR
    cells = (kpi("Equity", money(v["equity"]), "from IBKR" if ibkr else f"started {money(v['starting_cash'])}")
             + kpi("Return", pct(v["return"]), f"since {v['since']}", tone(v["return"]))
             + kpi("SPY, same days", pct(v["benchmark_return"]), gap)
             + kpi("Cash", money(day["cash"]), "from IBKR" if ibkr else f"{day['cash'] / v['equity'] * 100:.2f}% of equity" if v["equity"] else "")
             + kpi("Positions", str(len(day["positions"])), f"{money(day['holdings'])} held")
             + kpi("Commissions" if ibkr else "Fees paid", money(totals.get("fees"), cents=True), f"{totals.get('fills', 0)} fills"))
    return panel(f'<div class="kstrip">{cells}</div>')


def positions(day: dict) -> str:
    rows = [[p["symbol"], shares(p["quantity"]), money(p["avg_price"], True), money(p["price"], True), money(p["value"]),
             f"{p['weight'] * 100:.1f}%" if p.get("weight") is not None else "—",
             (signed_money((p["price"] - p["avg_price"]) * p["quantity"]), tone((p["price"] - p["avg_price"]) * p["quantity"])),
             (p.get("since") or "—")[5:] or "—"] for p in sorted(day["positions"], key=lambda p: -abs(p["value"] or 0))]
    return table([("Symbol", True), ("Shares", False), ("Avg cost", False), ("Last close", False), ("Value", False), ("Weight", False),
                  ("Unrealized", False), ("Held since", False)], rows, "No positions after this day.")


def side(quantity) -> tuple[str, str]:
    return ("Buy", "l c-up") if quantity > 0 else ("Sell", "l c-down")


def orders(v: dict) -> str:
    """The orders waiting for the next open. On IBKR: what was sent and what IBKR said of each."""
    day, opens = v["day"], v["next_open"]
    waiting = day.get("open_orders") or []
    price = {p["sid"]: p["price"] for p in day["positions"]}
    if v["broker"] != trade.IBKR:
        note = f"Placed after the {day['day']} close. The simulated broker fills them at the {opens} open."
        rows = [[o["symbol"], side(o["quantity"]), shares(o["quantity"]), ("Market on open", "l txt"),
                 money(abs(o["quantity"]) * price[o["sid"]]) if o.get("sid") in price else "—", (o.get("tag") or "—", "l txt")]
                for o in waiting]
        head = [("Symbol", True), ("Side", True), ("Shares", False), ("Type", True), ("About", False), ("Why", True)]
    else:
        sent = v["sent"]
        by_id = {o["order_id"]: o for o in (sent or {}).get("orders", [])}
        at = (sent or {}).get("sent_at")
        note = (f"Placed after the {day['day']} close and sent to IBKR by the node, once. They fill at the {opens} open." if sent else
                f"Placed after the {day['day']} close. Not sent to IBKR yet: the node sends them at its next wake-up.")
        rows = []
        for o in waiting:
            s = by_id.get(o["order_id"])
            where = f"{at[11:]} · id {s['ib_order_id']}" if s and at and s.get("ib_order_id") else "not sent" if not s else "refused"
            said = (s.get("error") or s.get("status") or "—") if s else "—"
            rows.append([o["symbol"], side(o["quantity"]), shares((s or o)["quantity"]), ("Market on open", "l txt"), (where, "l"),
                         (said, "l txt c-down" if s and (s.get("error") or s.get("status") in trade.BAD) else "l txt")])
        head = [("Symbol", True), ("Side", True), ("Shares", False), ("Type", True), ("Sent to IBKR", True), ("IBKR status", True)]
    return f'<div class="note">{e(note)}</div>' + table(head, rows, f"No orders for the {opens} open.")


def fills(v: dict) -> str:
    rows = [[f["day"][5:], (f["symbol"], "l"), side(f["quantity"]), shares(f["quantity"]), money(f["price"], True),
             money(abs(f["quantity"] * f["price"])), money(f["fee"], True)] for f in v["fills"]]
    more = f'<div class="foot">The newest {len(rows)} of {v["fills_total"]} fills. All of them: GET /fills.</div>' if v["fills_total"] > len(rows) else ""
    return table([("Day", True), ("Symbol", True), ("Side", True), ("Shares", False), ("Price", False), ("Amount", False), ("Fee", False)],
                 rows, "No fills yet: the first orders fill at the next open.") + more


def days(v: dict) -> str:
    rows = [[r["day"], money(r["equity"]), (pct(r["change"]), tone(r["change"]) or "c-muted"),
             (pct(r["benchmark_change"]), tone(r["benchmark_change"]) or "c-muted"), str(r.get("fills", 0)), money(r.get("traded")),
             money(r.get("fees"), True), "—" if r["positions"] is None else str(r["positions"])] for r in v["days"]]
    return table([("Day", True), ("Equity", False), ("Day", False), ("SPY", False), ("Fills", False), ("Traded", False), ("Fees", False),
                  ("Positions", False)], rows, "No days yet.")


def tabbed(v: dict) -> str:
    day = v["day"]
    counts = {"positions": len(day["positions"]), "orders": len(day.get("open_orders") or []), "fills": v["fills_total"],
              "days": max(0, len(v["curve"]) - 1), "log": ""}
    buttons = "".join(f'<button class="tab" role="tab" data-tab="{key}" aria-current="false">{e(label)} <span class="num">{counts[key]}</span></button>'
                      for key, label in TABS)
    log = '<div class="log">' + "".join(f"<div>{e(line)}</div>" for line in v["log"]) + "</div>" if v["log"] else '<div class="empty">The log is empty.</div>'
    parts = {"positions": positions(day), "orders": orders(v), "fills": fills(v), "days": days(v), "log": log}
    return panel(f'<div class="tabs" role="tablist" aria-label="Account">{buttons}</div>'
                 + "".join(f'<div id="tab-{key}" role="tabpanel">{parts[key]}</div>' for key, _ in TABS))


def what_next(v: dict, cloud: bool) -> str:
    day, opens, ibkr = v["day"], v["next_open"], v["broker"] == trade.IBKR
    n = len(day.get("open_orders") or [])
    fill = (f"{n} orders, {'already at IBKR, ' if v['sent'] else ''}fill at the {opens} open" if ibkr else
            f"{n} orders fill at the {opens} open (simulated)") if n else f"no orders wait for the {opens} open"
    minutes = int(v["state"].get("every") or node_mod.EVERY) // 60
    data = (f"the data node writes {opens}; the node trades it within {minutes} minutes" if cloud else
            f"the node updates the data to {opens} and trades it")
    rows = [("09:30 ET", fill), ("after 17:00", data)]
    if v["next_wake"] is not None:
        rows.append(("now" if v["next_wake"] < 60 else f"in {v['next_wake'] / 60:.0f} min", "next wake-up"))
    return panel(ph("What happens next") + '<div class="next">' + "".join(f"<div><b>{e(a)}</b><span>{e(b)}</span></div>" for a, b in rows) + "</div>")


def node_facts(v: dict) -> str:
    state, day = v["state"], v["day"] or {}
    segment = (v["account"]["segments"] or [{}])[-1] if v["account"] else {}
    params = " · ".join(f"{k} {val}" for k, val in (segment.get("params") or {}).items()) or "—"
    return panel(ph("Node") + facts([
        ("Container", state.get("container") or "—"), ("API", f"127.0.0.1:{v['port']}" if v["port"] else "—"),
        ("Wakes every", f"{int(state.get('every') or node_mod.EVERY) // 60} min"), ("Started", state.get("started_at") or "—"),
        ("Last tick", state.get("last_tick") or "—"), ("Data through", v["latest"] or "—"), ("Data version", day.get("data_version") or "—"),
        ("Strategy code", " · ".join(x for x in (day.get("commit"), (day.get("code") or "")[:8]) if x) or "—"), ("Parameters", params)]))


def ibkr_facts(v: dict) -> str:
    day, sent, last = v["day"], v["sent"], v["state"].get("last_result") or {}
    said = day.get("broker") or {}
    waiting = len(day.get("open_orders") or [])
    taken = len(sent["orders"]) - len(trade.not_taken(sent)) if sent else 0
    left = day.get("warnings") or []
    return panel(ph("IBKR") + facts([
        ("Account", f"{mask(said.get('account'))} (paper)"),
        ("IB Gateway", "did not answer at the last tick" if last.get("state") == "failed" else "answered at the last tick"),
        (f"Orders sent for {(v['next_open'] or '')[5:]}", f"{taken} of {waiting}"), ("Last sent", (sent or {}).get("sent_at") or "—"),
        ("Net liquidation", money(said.get("net_liq"))), ("Positions left alone", str(len(left)))])
        + ("".join(f'<div class="foot">{e(w)}</div>' for w in left)))


def segments(v: dict) -> str:
    rows = [(f"{s['n']} · {s.get('reason') or ''}", f"{s['start']} → {s.get('end') or ''}".rstrip()) for s in reversed(v["account"]["segments"])]
    return panel(ph("Segments", str(len(rows))) + facts(rows)
                 + '<div class="foot">A new segment starts when the node restarts or the code or its parameters change. The account goes on.</div>')


def node(v: dict, rows: list[dict], here: tuple[str, str], host: str, cloud: bool, now: datetime | None = None) -> str:
    """The page of one node. v: view.one; rows: view.all_nodes (the strip); here: the node that serves the page."""
    now = now or datetime.now(UTC)
    kind = STATUS[v["status"]][0]
    meta = " · ".join(x for x in (f"data through {v['latest']}" if v["latest"] else "", f"next open {v['next_open']}" if v["next_open"] else "",
                                  f"last tick {ago(v['state'].get('last_tick'), now)}") if x)
    head = (f'<div class="head"><h1>{e(v["name"])}</h1>{pill(v["broker"], "pill-accent")}{pill(v["status"], kind)}'
            f'<span class="grow"></span><span class="head-meta num">{e(meta)}</span></div>')
    body = strip(rows, here, (v["name"], v["broker"]), host) + head + banner(v) + kpis(v)
    if v["day"] is not None:
        since = f"since {v['since']} · {max(0, len(v['curve']) - 1)} trading days"
        rail = what_next(v, cloud) + (ibkr_facts(v) if v["broker"] == trade.IBKR else "") + node_facts(v) + segments(v)
        body += (f'<div class="work"><div class="work-main">{panel(ph("Equity against SPY", since) + chart(v["curve"], v["name"]))}'
                 f'{tabbed(v)}</div><aside class="work-rail">{rail}</aside></div>')
    else:
        body += f'<div class="work"><aside class="work-rail">{node_facts(v)}</aside></div>'
    return shell(f"{v['name']} on {v['broker']} · QuantLab", "Live node", body, SCRIPT)


# -- All nodes --

def nodes(rows: list[dict], here: tuple[str, str], host: str, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    running = [r for r in rows if r["status"] in (node_mod.RUNNING, view.WAITING)]
    equity = [r["equity"] for r in rows if r["equity"] is not None]
    waiting = [r["orders"] for r in running if r["orders"] is not None]
    through = max((r["latest"] for r in rows if r["latest"]), default=None)
    opens = min((r["next_open"] for r in running if r["next_open"]), default=None)
    cells = (kpi("Running", str(len(running)), f"of {len(rows)} nodes") + kpi("Equity, all accounts", money(sum(equity)) if equity else "—")
             + kpi("Orders for the next open", str(sum(waiting)) if waiting else "—", opens or "") + kpi("Data through", through or "—"))
    body = []
    for r in rows:
        link = f'<a href="{e(url(r, here, host))}">{e(r["name"])}</a>'
        orders_text = "—" if r["orders"] is None or r["status"] not in (node_mod.RUNNING, view.WAITING) else str(r["orders"])
        body.append([(link, None), (r["broker"], "l"), (pill(r["status"], STATUS[r["status"]][0]), None), money(r["equity"]),
                     (pct(r["return"]), tone(r["return"])), pct(r["benchmark_return"]), r["latest"] or "—", r["next_open"] or "—",
                     orders_text, ago(r["last_tick"], now), f":{r['port']}" if r["port"] else "—"])
    grid = table([("Strategy", True), ("Broker", True), ("Node", True), ("Equity", False), ("Return", False), ("SPY", False),
                  ("Data through", False), ("Next open", False), ("Orders", False), ("Last tick", False), ("API", False)], body,
                 "No node has been started on this laptop: uv run ql live start <name>")
    grid = grid.replace('<th scope="row">', '<th scope="row" class="l">').replace("<td>" + '<span class="pill', '<td class="l"><span class="pill')
    stopped = len(rows) - len(running)
    page = (f'<div class="head"><h1>Live nodes</h1><span class="lede-in">on this laptop · {len(running)} running, {stopped} not</span></div>'
            + panel(f'<div class="kstrip">{cells}</div>') + panel(ph("Nodes", "read from data/live/ by the node that serves this page") + grid)
            + '<p class="lede">Every running node serves this same page at <span class="code">/nodes</span>, read from the files all nodes write. '
              "A strategy's name opens that node's own page on its own port; a stopped node's page is shown by whichever node you are on.</p>")
    return shell("Live nodes · QuantLab", "All nodes", page)
