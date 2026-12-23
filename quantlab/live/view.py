"""What a node's page shows (page.py draws it), read from the files the node writes: node.json, its account, the day
files, node.log, an IBKR send's record. Read-only.

    summary(settings, name, broker)  the node in a line: its state and its account's last day
    every(settings)                  every node on this machine in a line (the data node's page lists them)
    one(settings, name, broker)      everything the page shows
"""
from __future__ import annotations

from datetime import UTC, date, datetime

from . import node, paper, trade

DAYS = 30           # trading days in the page's table of days
FILLS = 50
LINES = 50          # lines of node.log
WAITING = "waiting for data"


def summary(settings, name: str, broker: str, now: float | None = None) -> dict:
    """One node in a line: {"name", "broker", "status" (node.status, or WAITING while it runs and its data is behind),
    "port" (while it runs), "last_tick", "since", "equity", "starting_cash", "return", "benchmark_return", "latest",
    "next_open"}. The account's figures are None before its first tick."""
    root = settings.data_root
    state = node.read_state(settings, name, broker=broker)
    status = node.status(settings, name, now=now, broker=broker)
    running = status == node.RUNNING
    acct = paper.running(paper.read_accounts(root, name, broker))
    index = (paper.read_days(root, name, acct["id"], broker) if acct else None) or {}
    days = index.get("days") or []
    out = {"name": name, "broker": broker, "status": WAITING if running and state.get("waiting") else status,
           "port": state.get("port") if running else None, "last_tick": state.get("last_tick"),
           "since": (acct or {}).get("start"), "starting_cash": (acct or {}).get("cash"), "latest": index.get("latest"),
           "next_open": index.get("next_open"), "equity": None, "return": None, "benchmark_return": None}
    if days:
        start, last = float(acct["cash"]), days[-1]
        marks = [r["benchmark"] for r in days if r.get("benchmark")]
        out["equity"] = last["equity"]
        out["return"] = last["equity"] / start - 1 if start else None
        out["benchmark_return"] = marks[-1] / marks[0] - 1 if len(marks) > 1 else (0.0 if marks else None)
    return out


def every(settings, now: float | None = None) -> list[dict]:
    """Every node on this machine, each its summary plus {"orders": how many orders wait for its next open (None before
    its first day), "now": what it is doing or why it is not trading, in a sentence, "command": the command that sentence
    calls for (None while it runs)}."""
    out = []
    for name, broker in node.nodes(settings):
        row = summary(settings, name, broker, now)
        state = node.read_state(settings, name, broker=broker)
        me = f"{name}{node.flag(broker)}"
        row["orders"], row["command"] = _waiting_orders(settings, name, broker, row["latest"]), None
        if row["status"] == WAITING:
            row["now"] = state["waiting"]
        elif row["status"] == node.RUNNING:
            row["now"] = ("a tick is running" if state.get("ticking")
                          else (state.get("last_result") or {}).get("detail") or "started: its first tick has not finished")
        elif row["status"] == node.FAILED:
            row["now"], row["command"] = state["failed"], f"uv run ql live logs {me}"
        elif row["status"] == node.CRASHED:
            row["now"], row["command"] = "went quiet: its container died, or Docker is not running", f"uv run ql live start {me}"
        else:
            stopped = (state.get("stopped_at") or "")[:10]
            row["now"] = f"stopped{f' {stopped}' if stopped else ''}; its account stays"
            row["command"] = f"uv run ql live start {me}"
        out.append(row)
    return out


def _waiting_orders(settings, name: str, broker: str, latest: str | None) -> int | None:
    acct = paper.running(paper.read_accounts(settings.data_root, name, broker))
    if not acct or not latest:
        return None
    try:
        return len(paper.read_day(settings.data_root, name, acct["id"], date.fromisoformat(latest), broker).get("open_orders") or [])
    except FileNotFoundError:
        return None


def one(settings, name: str, broker: str, now: float | None = None) -> dict:
    """Everything the page of one node shows: its summary, plus {"state" (node.json), "account" (id, segments),
    "day" (the last day's file), "days" (newest first, each with its day's and the benchmark's change and its number of
    positions; DAYS at most), "curve" (equity and the benchmark at the same start, oldest first), "totals", "fills",
    "log" (newest first), "sent" (IBKR: the record of the send for the next open), "next_wake" (seconds, None when
    not running)}."""
    root = settings.data_root
    out = summary(settings, name, broker, now)
    state = node.read_state(settings, name, broker=broker)
    acct = paper.running(paper.read_accounts(root, name, broker))
    index = (paper.read_days(root, name, acct["id"], broker) if acct else None) or {}
    rows = index.get("days") or []
    out.update(state=state, account=acct, day=None, days=[], curve=[], totals=index.get("totals") or {}, fills=[],
               fills_total=0, sent=None, log=_log(settings, name, broker), next_wake=_next_wake(state, out["status"], now))
    if not rows:
        return out
    out["day"] = paper.read_day(root, name, acct["id"], date.fromisoformat(index["latest"]), broker)
    start = float(acct["cash"])
    first_mark = next((r["benchmark"] for r in rows if r.get("benchmark")), None)
    out["curve"] = [{"day": r["day"], "equity": r["equity"],
                     "benchmark": start * r["benchmark"] / first_mark if first_mark and r.get("benchmark") else None} for r in rows]
    shown = []
    for i in range(len(rows) - 1, max(len(rows) - 1 - DAYS, -1), -1):
        r, prev = rows[i], rows[i - 1] if i else None
        try:
            held = len(paper.read_day(root, name, acct["id"], date.fromisoformat(r["day"]), broker).get("positions") or [])
        except FileNotFoundError:
            held = None
        shown.append({**r, "positions": held,
                      "change": r["equity"] / prev["equity"] - 1 if prev and prev["equity"] else None,
                      "benchmark_change": r["benchmark"] / prev["benchmark"] - 1 if prev and prev.get("benchmark") and r.get("benchmark") else None})
    out["days"] = shown
    got = paper.fills(root, name, acct["id"], rows, limit=FILLS, broker=broker)
    out["fills"], out["fills_total"] = got.get("orders") or [], got.get("total") or 0
    if broker == trade.IBKR and index.get("next_open"):
        record = trade.sent_path(root, name, date.fromisoformat(index["next_open"]))
        out["sent"] = trade.read_sent(record) if record.is_file() else None
    return out


def _log(settings, name: str, broker: str) -> list[str]:
    f = node.folder(settings, name, broker) / "node.log"
    return list(reversed(f.read_text(encoding="utf-8").splitlines()[-LINES:])) if f.is_file() else []


def _next_wake(state: dict, status: str, now: float | None) -> float | None:
    """Seconds until the node wakes again, from its last tick and its interval; 0 while a tick runs."""
    if status not in (node.RUNNING, WAITING) or not state.get("last_tick"):
        return None
    if state.get("ticking"):
        return 0.0
    last = datetime.strptime(state["last_tick"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC).timestamp()
    every = int(state.get("every") or node.EVERY)
    left = last + every - (now if now is not None else datetime.now(UTC).timestamp())
    return max(0.0, left)

