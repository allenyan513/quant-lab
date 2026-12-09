"""Paper trading (2026-12-02): a strategy trades forward on simulated money, on a laptop, in a `ql paper` node
(quantlab/live/node.py, which calls step() after each close).

One strategy has at most one running **account** (a1, a2, ...): a continuous equity curve. When the strategy's code (or
config parameters) changes, the account keeps its cash and positions and a new **segment** starts the next night.

Each night the current segment is **replayed** from its first day to D, the next trading day: a backtest of the segment
with the fill rules of quantlab/engine/brokerage.py, which stops at D's open (quantlab/engine/paper.py). Each trading day
that is not stored yet is written once, and never changed. A replay works for any strategy, whatever it keeps in memory
(a restart every night would not). If the replay of a day already stored no longer gives the same equity (corrected data,
a changed engine), the new day is marked with "drift".

    step(settings, store, strategy, D)    one night for one strategy -> (state, detail)
    read_accounts / read_days / read_day  what is stored (the node and the next night read these)

The files, in <data>/paper/ on the laptop only (never uploaded):
    paper/<strategy>/index.json                {"strategy", "accounts": [{"id", "start", "end", "status", "cash", "reason",
                                                 "segments": [{"n", "start", "end", "from", "code", "params", "commit"}]}]}
    paper/<strategy>/<account>/index.json      {"strategy", "account", "latest", "next_open", "totals", "statistics",
                                                 "days": [{"day", "segment", "cash", "equity", "benchmark", "fills", "fees",
                                                           "dividends", "drift"}]}
    paper/<strategy>/<account>/<day>.json      one per trading day, never changed once written (format 1):
        {"format", "strategy", "account", "segment", "day", "cash", "holdings", "equity", "benchmark", "dividends",
         "positions": [{"symbol", "sid", "quantity", "avg_price", "price", "value", "weight", "since"}],   since: held without a break from
         "fills": [{"order_id", "symbol", "sid", "quantity", "price", "fee", "tag"}],      filled at that day's open
         "orders_next": [{"order_id", "symbol", "sid", "quantity", "tag", "placed", "status"}], placed after that open, for the next one
         "log": [...], "code", "engine", "commit", "data_version", "generated_at", "backfilled", "drift"}
An account's first file is the night before its first trading day: the starting cash and the first orders.
"""
from __future__ import annotations

import json
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from pathlib import Path

from quantlab.core.errors import QuantLabError
from quantlab.data import calendar as cal
from quantlab.engine import registry

FORMAT = 1
PREFIX = "paper"
OPEN = time(9, 30)
DRIFT = 0.01                        # dollars: a stored day whose replayed equity differs by more than this has drifted


class PaperError(QuantLabError):
    """A paper night that could not be run (the algorithm failed)."""


@dataclass(frozen=True)
class PaperStrategy:
    id: str                         # = folder name under strategies/
    dir: Path
    code: str                       # engine/registry.code_fingerprint: the folder's code + config parameters; a change starts a new segment
    params: dict[str, str] = field(default_factory=dict)


# -- Paths and reads --

def accounts_path(strategy_id: str) -> str:
    return f"{PREFIX}/{strategy_id}/index.json"


def days_path(strategy_id: str, account: str) -> str:
    return f"{PREFIX}/{strategy_id}/{account}/index.json"


def day_path(strategy_id: str, account: str, day: date) -> str:
    return f"{PREFIX}/{strategy_id}/{account}/{day.isoformat()}.json"


def _file(root: str | Path, rel: str) -> Path:
    return Path(root) / rel


def read_accounts(root: str | Path, strategy_id: str) -> dict | None:
    f = _file(root, accounts_path(strategy_id))
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def read_days(root: str | Path, strategy_id: str, account: str) -> dict | None:
    f = _file(root, days_path(strategy_id, account))
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def read_day(root: str | Path, strategy_id: str, account: str, day: date) -> dict:
    f = _file(root, day_path(strategy_id, account, day))
    if not f.is_file():
        raise FileNotFoundError(f"{strategy_id} account {account} has no stored day {day}")
    return json.loads(f.read_text(encoding="utf-8"))


def running(accounts: dict | None) -> dict | None:
    return next((a for a in (accounts or {}).get("accounts", []) if a["status"] == "running"), None)


# -- One night --

def step(settings, store, strategy: PaperStrategy, as_of: date, now: datetime | None = None) -> tuple[str, str]:
    """One night for one strategy: as_of = D, the next trading day (the pipeline's grading day); T = the day just closed.
    Returns (state, detail): done = days written; skipped = T is stored already. Raises PaperError when the algorithm fails."""
    root = Path(store.root)
    last_close = cal.prev_session(as_of)
    accounts = read_accounts(root, strategy.id) or {"strategy": strategy.id, "accounts": []}
    acct = running(accounts)
    if acct is None:
        acct = {"id": f"a{len(accounts['accounts']) + 1}", "start": as_of.isoformat(), "end": None, "status": "running",
                "cash": None, "reason": None, "segments": []}
        accounts["accounts"].append(acct)
        index = {"strategy": strategy.id, "account": acct["id"], "latest": None, "next_open": None, "days": []}
    else:
        index = read_days(root, strategy.id, acct["id"]) or {"strategy": strategy.id, "account": acct["id"], "latest": None,
                                                              "next_open": None, "days": []}
    stored = {date.fromisoformat(d["day"]): d for d in index["days"]}
    last = max(stored) if stored else None
    if last is not None and last >= last_close:
        return "skipped", f"{day_path(strategy.id, acct['id'], last_close)} already exists"

    notes = []
    seg = acct["segments"][-1] if acct["segments"] else None
    if seg is not None and seg["code"] != strategy.code and registry.same(seg["code"], strategy.code) is None:
        seg["code"] = strategy.code                 # recorded before fingerprints changed format (2026-12-03): the same segment goes on
        notes.append("code fingerprint recorded in the new format; segment goes on")
    if seg is None or seg["code"] != strategy.code:
        if seg is not None:
            seg["end"] = last.isoformat() if last else None
            notes.append(f"code changed: segment {seg['n']} ended, segment {seg['n'] + 1} starts")
        seg = {"n": len(acct["segments"]) + 1, "start": (cal.next_session(last) if last else as_of).isoformat(), "end": None,
               "from": last.isoformat() if last else None, "code": strategy.code, "params": strategy.params,
               "commit": settings.code_version}
        acct["segments"].append(seg)
    initial = None
    if seg["from"]:
        prev = read_day(root, strategy.id, acct["id"], date.fromisoformat(seg["from"]))
        initial = {"cash": prev["cash"], "positions": [{k: p[k] for k in ("sid", "quantity", "avg_price", "price")}
                                                       for p in prev["positions"]]}

    st, log_lines = _replay(store, strategy, date.fromisoformat(seg["start"]), as_of, initial)
    stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    common = {"code": strategy.code, "engine": registry.engine_fingerprint(), "commit": settings.code_version,
              "data_version": store.version, "generated_at": stamp}

    drift = None
    for row in st["days"]:
        d = date.fromisoformat(row["day"])
        if d in stored and abs(stored[d]["equity"] - row["equity"]) > DRIFT:
            drift = {"first_day": row["day"], "stored_equity": stored[d]["equity"], "replay_equity": row["equity"]}
            notes.append(f"drift: the replay of {row['day']} gives equity {row['equity']:,.2f}, stored {stored[d]['equity']:,.2f}")
            break

    files: list[tuple[date, dict]] = []
    if last is None:                                      # a new account: the night before its first day
        first_day = date.fromisoformat(seg["start"])
        cash = st["start_cash"]
        acct["cash"] = cash
        files.append((cal.prev_session(first_day), {
            "cash": cash, "holdings": 0.0, "equity": cash, "benchmark": st["benchmark_last"], "dividends": 0.0, "positions": [],
            "fills": [],
            "orders_next": _orders_between(st["orders"], None, _at_open(first_day)),
            "log": _lines_between(log_lines, None, _at_open(first_day))}))
    held = {p["sid"]: p.get("since") for p in read_day(root, strategy.id, acct["id"], last)["positions"]} if last else {}
    replayed = [r for r in st["days"] if last is None or date.fromisoformat(r["day"]) > last]
    for row in replayed:
        d = date.fromisoformat(row["day"])
        nxt = cal.next_session(d)
        positions = [{**p, "since": held.get(p["sid"]) or d.isoformat()} for p in _weighted(row["positions"], row["equity"])]
        held = {p["sid"]: p["since"] for p in positions}
        files.append((d, {
            "cash": row["cash"], "holdings": row["holdings"], "equity": row["equity"], "benchmark": row["benchmark"],
            "dividends": row["dividends"],
            "positions": positions,
            "fills": [_fill(f) for f in st["fills"] if f["day"] == row["day"]],
            "orders_next": _orders_between(st["orders"], _at_open(d), _at_open(nxt)),
            "log": _lines_between(log_lines, _at_open(d), _at_open(nxt))}))

    for d, body in files:
        is_last = d == last_close
        doc = {"format": FORMAT, "strategy": strategy.id, "account": acct["id"], "segment": seg["n"], "day": d.isoformat(),
               **body, **common, "backfilled": not is_last, "drift": drift if is_last else None}
        _write(root, day_path(strategy.id, acct["id"], d), doc)
        index["days"].append({"day": d.isoformat(), "segment": seg["n"], "cash": doc["cash"], "equity": doc["equity"],
                              "benchmark": doc["benchmark"], "fills": len(doc["fills"]),
                              "fees": round(sum((f["fee"] or 0.0 for f in doc["fills"]), 0.0), 6), "dividends": doc["dividends"],
                              "traded": round(sum((abs(f["quantity"] * f["price"]) for f in doc["fills"]), 0.0), 2),
                              "log": len(doc["log"]), "drift": doc["drift"] is not None})
    index["days"].sort(key=lambda r: r["day"])
    index["totals"], index["statistics"], index["charts"] = summary(acct, index["days"])
    index["latest"], index["next_open"] = index["days"][-1]["day"] if index["days"] else None, as_of.isoformat()
    _write(root, days_path(strategy.id, acct["id"]), index)
    _write(root, accounts_path(strategy.id), accounts)

    last_doc = files[-1][1] if files else None
    if last_doc is None:
        return "done", f"{strategy.id} {acct['id']}: nothing new to store"
    detail = (f"{day_path(strategy.id, acct['id'], files[-1][0])}: equity {last_doc['equity']:,.2f}, "
              f"{len(last_doc['positions'])} positions, {len(last_doc['orders_next'])} orders for {as_of}")
    if len(files) > 1:
        detail += f" ({len(files)} days written)"
    return "done", "; ".join([detail, *notes])


# -- Pieces --

def summary(account: dict, days: list[dict]) -> tuple[dict, dict, dict]:
    """(totals, statistics, charts) of an account from its days index rows, computed each night and kept in the index (the console
    reads them without pandas). The first row is the night before the first trading day. Statistics and charts (Equity, Drawdown)
    come from engine/statistics.summarize, the same function and the same shapes as a backtest's."""
    trading = [r for r in days if r["day"] >= account["start"]]
    totals = {"trading_days": len(trading), "fills": sum(r["fills"] for r in trading),
              "fees": round(sum((r.get("fees") or 0.0 for r in trading), 0.0), 2),
              "dividends": round(sum((r.get("dividends") or 0.0 for r in trading), 0.0), 2),
              "traded": round(sum((r.get("traded") or 0.0 for r in trading), 0.0), 2)}
    if not trading or not account.get("cash"):
        return totals, {}, {}
    import pandas as pd  # lazy: loads pandas

    from quantlab.engine.statistics import summarize  # lazy: loads pandas
    equity = pd.Series([r["equity"] for r in trading], index=[date.fromisoformat(r["day"]) for r in trading])
    marks = [r for r in days if r.get("benchmark") is not None]
    bench = pd.Series([r["benchmark"] for r in marks], index=[date.fromisoformat(r["day"]) for r in marks]) if marks else None
    cash = pd.Series([r.get("cash") for r in trading], index=equity.index, dtype=float)
    stats, charts = summarize(equity, float(account["cash"]), bench, traded=totals["traded"], fees=totals["fees"],
                              dividends=totals["dividends"], fills=totals["fills"], cash=cash)
    return totals, stats, charts


# -- Reading an account the way a backtest's run directory is read (quantlab/engine/report.py) --

def fills(root: str | Path, strategy_id: str, account: str, days: list[dict], limit: int, offset: int = 0,
          symbol: str | None = None) -> dict:
    """{total, orders}: the account's fills, newest first, in the shape of a backtest's trades.csv rows.
    Reads only the day files the page needs (the days index counts each day's fills); a symbol filter reads every day with fills."""
    want = symbol.strip().upper() if symbol else None
    rows = [r for r in reversed(days) if r.get("fills")]
    out: list[dict] = []

    def of(r: dict) -> list[dict]:
        doc = read_day(root, strategy_id, account, date.fromisoformat(r["day"]))
        return [{"day": r["day"], "symbol": f["symbol"], "quantity": f["quantity"], "price": f["price"], "fee": f["fee"],
                 "tag": f.get("tag") or ""} for f in reversed(doc["fills"])]

    if want:
        every = [f for r in rows for f in of(r) if f["symbol"].upper() == want]
        return {"total": len(every), "orders": every[offset:offset + limit]}
    total, seen = sum(r["fills"] for r in rows), 0
    for r in rows:
        if seen + r["fills"] > offset and len(out) < limit:
            got = of(r)
            out.extend(got[max(0, offset - seen):])
        seen += r["fills"]
        if len(out) >= limit:
            break
    return {"total": total, "orders": out[:limit]}


def _replay(store, strategy: PaperStrategy, first: date, as_of: date, initial: dict | None) -> tuple[dict, list[str]]:
    from quantlab.engine.api import run_algorithm  # lazy: loads pandas
    with tempfile.TemporaryDirectory(prefix="ql-paper-") as tmp:
        run_dir = Path(tmp) / "run"
        r = run_algorithm(strategy.dir, store=store, start=first, end=as_of, paper=True, initial=initial, run_dir=run_dir,
                          objects_dir=Path(tmp) / "objects", where="paper")
        lines = (run_dir / "log.txt").read_text(encoding="utf-8").splitlines() if (run_dir / "log.txt").is_file() else []
        if r.status != "completed":
            raise PaperError(f"{strategy.id} replay {first}..{as_of} failed: {r.error}; last lines of the log: {' | '.join(lines[-5:])}")
        return json.loads((run_dir / "paper.json").read_text(encoding="utf-8")), lines


def _at_open(d: date) -> datetime:
    return datetime.combine(d, OPEN)


def _orders_between(orders: list[dict], start: datetime | None, end: datetime) -> list[dict]:
    """Orders placed from start (an open, inclusive) to end (the next open, exclusive): what that night sent to the next open."""
    out = []
    for o in orders:
        at = datetime.fromisoformat(o["placed"])
        if (start is None or at >= start) and at < end:
            out.append({k: o[k] for k in ("order_id", "symbol", "sid", "quantity", "tag", "placed", "status")})
    return out


def _lines_between(lines: list[str], start: datetime | None, end: datetime) -> list[str]:
    out = []
    for line in lines:
        try:
            at = datetime.strptime(line[:19], "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        if (start is None or at >= start) and at < end:
            out.append(line)
    return out


def _weighted(positions: list[dict], equity: float) -> list[dict]:
    out = []
    for p in positions:
        value = p["quantity"] * p["price"] if p.get("price") is not None else None
        out.append({**p, "value": value, "weight": value / equity if value is not None and equity else None})
    return out


def _fill(f: dict) -> dict:
    return {k: f[k] for k in ("order_id", "symbol", "sid", "quantity", "price", "fee", "tag")}


def _write(root: Path, rel: str, body: dict) -> Path:
    target = Path(root) / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(body, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return target
