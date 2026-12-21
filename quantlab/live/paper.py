"""The simulated broker (2026-12-02; `ql live start <name>`, broker "sim"): a strategy trades forward on simulated money, on a
laptop, in a node (quantlab/live/node.py, which holds a Trader and calls its tick() each time it wakes). An account at a real
broker is the same Trader with the broker's account and fills in place of the simulated ones (quantlab/live/trade.py).

One strategy has at most one running **account** (a1, a2, ...): a continuous equity curve.

The node keeps the strategy **in memory** (engine/api.LiveSession, 2026-12-20), as QuantConnect keeps a live algorithm: each
time the data gains a day, the strategy moves one day forward with the fill rules of quantlab/engine/brokerage.py: that day
from its open (the waiting orders fill) to its close, then the next day's events before its open, whose orders wait. The days
are the engine's own, so an account trades as a backtest of the same days does, whatever the strategy keeps in memory. Days
the node slept through are traded one by one when it wakes, the same way. Each trading day is written once, never changed.

A **segment** is one start of the strategy: a new account, a node that was restarted, or code (or config parameters) that
changed. The account goes on with its cash, its positions and its waiting orders; the strategy starts fresh, and rebuilds
what it can from set_warm_up and its object store (before 2026-12-20 every night replayed the segment from its first day).

    Trader(settings).tick(store, strategy, last)   trade every day the data has, for one strategy -> (state, detail)
    read_accounts / read_days / read_day           what is stored (the node and the report read these)

The files, in <data>/live/<strategy>/<broker>/ on the laptop only (never uploaded; before 2026-12-21 <data>/paper/<strategy>/
and <data>/live/<strategy>/, which nothing reads any more):
    index.json                {"strategy", "accounts": [{"id", "start", "end", "status", "cash", "reason",
                                "segments": [{"n", "start", "end", "from", "code", "params", "commit", "reason"}]}]}
    <account>/index.json      {"strategy", "account", "latest", "next_open", "totals", "statistics",
                                "days": [{"day", "segment", "cash", "equity", "benchmark", "fills", "fees",
                                          "dividends", "traded", "log"}]}
    <account>/objects/        the strategy's object store, kept from one segment to the next
    <account>/runs/s<n>/      segment n's run directory (log.txt, insights/, run.json), as a backtest's
    <account>/<day>.json      one per trading day, never changed once written (format 2; format 1 days, from
                              replays, also had "drift" and "backfilled", and no "open_orders"):
        {"format", "strategy", "account", "segment", "day", "cash", "holdings", "equity", "benchmark", "dividends",
         "positions": [{"symbol", "sid", "quantity", "avg_price", "price", "value", "weight", "since"}],   since: held without a break from
         "fills": [{"order_id", "symbol", "sid", "quantity", "price", "fee", "tag"}],      filled at that day's open
         "orders_next": [{"order_id", "symbol", "sid", "quantity", "tag", "placed", "status"}], placed after that open, for the next one
         "open_orders": [...], "next_order_id",     every order waiting for the next open, and where order ids go on: what a
                                                    restart resumes from
         "log": [...], "code", "engine", "commit", "data_version", "generated_at"}
An account's first file is the night before its first trading day: the starting cash and the first orders.
"""
from __future__ import annotations

import json
import shutil
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time
from pathlib import Path

from quantlab.core.errors import QuantLabError
from quantlab.data import calendar as cal
from quantlab.engine import registry

FORMAT = 2                          # 2 (2026-12-20): the strategy stays in memory, no replay; no drift; open_orders, next_order_id
HOME = "live"                       # every account is under <data>/live/<strategy>/<broker>/
SIM = "sim"                         # the simulated broker (this file); "ibkr" is quantlab/live/trade.py
OPEN = time(9, 30)


class PaperError(QuantLabError):
    """The strategy failed (it raised, could not be loaded, or called quit()): its session is over, and its node stops."""


@dataclass(frozen=True)
class PaperStrategy:
    id: str                         # = folder name under strategies/
    dir: Path
    code: str                       # engine/registry.code_fingerprint: the folder's code + config parameters; a change restarts the strategy (a new segment)
    params: dict[str, str] = field(default_factory=dict)


# -- Paths and reads --

# broker: "sim" (the default), or "ibkr" for an account at IBKR (quantlab/live/trade.py): the same files, side by side, so
# one strategy can trade on both at once.

def home(strategy_id: str, broker: str = SIM) -> str:
    """Where one strategy's account at one broker is kept, under <data>/."""
    return f"{HOME}/{strategy_id}/{broker}"


def accounts_path(strategy_id: str, broker: str = SIM) -> str:
    return f"{home(strategy_id, broker)}/index.json"


def days_path(strategy_id: str, account: str, broker: str = SIM) -> str:
    return f"{home(strategy_id, broker)}/{account}/index.json"


def day_path(strategy_id: str, account: str, day: date, broker: str = SIM) -> str:
    return f"{home(strategy_id, broker)}/{account}/{day.isoformat()}.json"


def _file(root: str | Path, rel: str) -> Path:
    return Path(root) / rel


def read_accounts(root: str | Path, strategy_id: str, broker: str = SIM) -> dict | None:
    f = _file(root, accounts_path(strategy_id, broker))
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def read_days(root: str | Path, strategy_id: str, account: str, broker: str = SIM) -> dict | None:
    f = _file(root, days_path(strategy_id, account, broker))
    return json.loads(f.read_text(encoding="utf-8")) if f.is_file() else None


def read_day(root: str | Path, strategy_id: str, account: str, day: date, broker: str = SIM) -> dict:
    f = _file(root, day_path(strategy_id, account, day, broker))
    if not f.is_file():
        raise FileNotFoundError(f"{strategy_id} account {account} has no stored day {day}")
    return json.loads(f.read_text(encoding="utf-8"))


def running(accounts: dict | None) -> dict | None:
    return next((a for a in (accounts or {}).get("accounts", []) if a["status"] == "running"), None)


# -- The account, traded forward --

class Trader:
    """One strategy's simulated account, traded forward in this process: what a "sim" node holds for as long as it runs.
    The strategy stays in memory between ticks (a LiveSession); the files are written through, one trading day at a time,
    and are all a restart needs."""

    broker = SIM                                      # the folder under <data>/live/<strategy>/
    keep = ()                                         # errors that are not the session's: it stays in memory (trade.Trader)

    def __init__(self, settings):
        self.settings = settings
        self.root = Path(settings.data_root)          # where the account's files are (the data read may be a newer copy: tick's store)
        self.session = None                           # engine/api.LiveSession, once begun
        self.strategy: PaperStrategy | None = None    # the one the session runs
        self._accounts: dict = {}
        self._acct: dict = {}
        self._seg: dict = {}
        self._index: dict = {}
        self._held: dict = {}                         # sid -> the day it has been held since
        self._log_at = 0                              # how far into the session's log.txt the day files have copied
        self._read = False                            # the session read data since it last rested

    def tick(self, store, strategy: PaperStrategy, last: date, now: datetime | None = None) -> tuple[str, str]:
        """Trade every day the data has (it ends on `last`) and the account has not. -> (state, detail): done = days written
        (or the account opened); skipped = nothing new. Raises PaperError when the strategy fails: its session is over.
        Any other error also ends the session; the next tick resumes from the files."""
        try:
            got = self._tick(store, strategy, last, now)
            if self._read:
                self._read = False
                self.session.rest()                       # the node sleeps now: the data read in this tick is let go
            return got
        except BaseException as e:
            if not isinstance(e, self.keep):
                self._drop()
            raise

    def close(self) -> None:
        """The node stops: on_end_of_algorithm, and the segment's run directory gets its last files."""
        session, self.session = self.session, None
        if session is not None and session.result is None:
            session.close()

    def _drop(self) -> None:
        try:
            self.close()
        except Exception:  # noqa: BLE001, S110 -- already failing: the first error is the one to report
            pass

    def _tick(self, store, strategy: PaperStrategy, last: date, now: datetime | None) -> tuple[str, str]:
        notes: list[str] = []
        if self.session is not None and strategy.code != self.strategy.code:
            self.close()                                  # as a redeploy: the strategy starts again below, from the account
        opened = None
        if self.session is None:
            opened = self._begin(store, strategy, last, now, notes)
        written = []
        while self.session.next_open <= last:
            written.append(self._advance(store, now))
        if opened is None and not written:
            return "skipped", "; ".join([f"{day_path(strategy.id, self._acct['id'], last, self.broker)} already exists", *notes])
        day, doc = written[-1] if written else opened
        detail = (f"{day_path(strategy.id, self._acct['id'], day, self.broker)}: equity {doc['equity']:,.2f}, "
                  f"{len(doc['positions'])} positions, {len(doc['open_orders'])} orders for {self.session.next_open}")
        if len(written) > 1:
            detail += f" ({len(written)} days written)"
        return "done", "; ".join([detail, *notes])

    def _begin(self, store, strategy: PaperStrategy, last: date, now, notes: list[str]) -> tuple[date, dict] | None:
        """Start the strategy: on a new account (its opening file is written: -> (day, file)), or on the one stored."""
        from quantlab.engine.api import LiveSession  # lazy: loads pandas
        accounts = read_accounts(self.root, strategy.id, self.broker) or {"strategy": strategy.id, "accounts": []}
        acct = running(accounts)
        index = read_days(self.root, strategy.id, acct["id"], self.broker) if acct else None
        new = acct is None
        if new:
            acct = {"id": f"a{len(accounts['accounts']) + 1}", "start": None, "end": None,
                    "status": "running", "cash": None, "reason": None, "segments": []}
            accounts["accounts"].append(acct)
        index = index or {"strategy": strategy.id, "account": acct["id"], "latest": None, "next_open": None, "days": []}
        latest = max((date.fromisoformat(d["day"]) for d in index["days"]), default=None)
        prev = read_day(self.root, strategy.id, acct["id"], latest, self.broker) if latest else None
        # the day the account waits for, and the account it has: a stored one goes on from its last day
        day, account = (cal.next_session(latest), _account_of(prev)) if prev else self._first(strategy, last)
        if new:
            acct["start"] = day.isoformat()
        seg = acct["segments"][-1] if acct["segments"] else None
        changed = seg is not None and registry.same(seg["code"], strategy.code) is False
        reason = "new account" if prev is None else "code changed" if changed else "restarted"
        if seg is not None and seg["start"] == day.isoformat():
            seg.update(code=strategy.code, params=strategy.params, commit=self.settings.code_version)   # it never traded a day: started again
        else:
            if seg is not None:
                seg["end"] = latest.isoformat() if latest else None
            seg = {"n": len(acct["segments"]) + 1, "start": day.isoformat(), "end": None,
                   "from": latest.isoformat() if latest else None, "code": strategy.code, "params": strategy.params,
                   "commit": self.settings.code_version, "reason": reason}
            acct["segments"].append(seg)
        if prev is not None:
            notes.append(f"{reason}: segment {seg['n']} starts fresh on the account as it was after {latest}")

        folder = self.root / home(strategy.id, self.broker) / acct["id"]
        run_dir = folder / "runs" / f"s{seg['n']}"
        shutil.rmtree(run_dir, ignore_errors=True)        # a segment that is started again: only this session's files
        self.session = LiveSession(strategy.dir, store=store, day=day, account=account, resume=account is not None,
                                   objects_dir=folder / "objects", kind=HOME, run_dir=run_dir,
                                   run_id=f"{strategy.id}-{acct['id']}-s{seg['n']}")
        self.strategy, self._accounts, self._acct, self._seg, self._index = strategy, accounts, acct, seg, index
        self._held = {p["sid"]: p.get("since") for p in prev["positions"]} if prev else {}
        self._log_at, self._read = 0, True
        self._run(self.session.begin, f"could not start for {day}")
        if prev is not None:
            _write(self.root, accounts_path(strategy.id, self.broker), accounts)       # the segment, recorded
            return None
        if account is not None:
            return None                                   # an account that exists elsewhere (a broker's): its first file is its first day
        st = self.session.state()                         # a new account: the night before its first day
        acct["cash"] = st["start_cash"]
        return self._store(cal.prev_session(day), st, now, {
            "cash": st["start_cash"], "holdings": 0.0, "equity": st["start_cash"], "benchmark": st["benchmark_last"],
            "dividends": 0.0, "positions": [], "fills": [],
            "orders_next": _orders_between(st["orders"], None, _at_open(day))})

    def _advance(self, store, now) -> tuple[date, dict]:
        """One more day: the one the session waits for. -> (day, its file)."""
        day, self._read = self.session.next_open, True
        real = self._real(day)                            # before the strategy moves: if this fails, the session is as it was
        st = self._run(lambda: self.session.advance(store, real), f"failed on {day}")
        row = st["days"][-1]
        if self._acct["cash"] is None:                    # an account that came with positions (a broker's): what it was worth at
            self._acct["cash"] = row["equity"]            # its first close is where its return counts from, not what they cost
        positions = [{**p, "since": self._held.get(p["sid"]) or row["day"]} for p in _weighted(row["positions"], row["equity"])]
        self._held = {p["sid"]: p["since"] for p in positions}
        return self._store(day, st, now, {
            "cash": row["cash"], "holdings": row["holdings"], "equity": row["equity"], "benchmark": row["benchmark"],
            "dividends": row["dividends"], "positions": positions,
            "fills": [_fill(f) for f in st["fills"] if f["day"] == row["day"]],
            "orders_next": _orders_between(st["orders"], _at_open(day), _at_open(cal.next_session(day)))})

    def _first(self, strategy: PaperStrategy, last: date) -> tuple[date, dict | None]:
        """A new account: (the day it waits for, the account it starts with). Paper: the day after the data's last, with
        the cash set_cash gives (None)."""
        return cal.next_session(last), None

    def _real(self, day: date) -> dict | None:
        """What a real broker did at `day`'s open (LiveSession.advance's `real`). Paper: None, the open is simulated."""
        return None

    def _more(self, day: date) -> dict:
        """More fields for `day`'s file."""
        return {}

    def _run(self, call, what: str):
        """A call into the strategy's session. If it fails, or the strategy calls quit(), the session is over: PaperError."""
        s, session = self.strategy, self.session
        try:
            got = call()
        except Exception as e:
            tail = " | ".join(self._lines()[-5:])
            raise PaperError(f"{s.id} {what}: {getattr(session.result, 'error', None) or repr(e)}; "
                             f"last lines of the log: {tail}") from e
        if session.stopped:
            raise PaperError(f"{s.id} {what}: the strategy called quit()")
        return got

    def _lines(self) -> list[str]:
        """The lines the session's log gained since the last day file."""
        f = self.session.results.run_dir / "log.txt"
        if not f.is_file():
            return []
        with f.open(encoding="utf-8") as h:
            h.seek(self._log_at)
            text = h.read()
            self._log_at = h.tell()
        return text.splitlines()

    def _store(self, day: date, st: dict, now, body: dict) -> tuple[date, dict]:
        """Write one day's file, once, and the two indexes with it."""
        s, acct, seg, index = self.strategy, self._acct, self._seg, self._index
        stamp = (now or datetime.now(UTC)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        doc = {"format": FORMAT, "strategy": s.id, "account": acct["id"], "segment": seg["n"], "day": day.isoformat(), **body,
               **self._more(day),
               "open_orders": st["open_orders"], "next_order_id": st["next_order_id"], "log": self._lines(),
               "code": s.code, "engine": registry.engine_fingerprint(), "commit": self.settings.code_version,
               "data_version": self.session.engine.store.version, "generated_at": stamp}
        _write(self.root, day_path(s.id, acct["id"], day, self.broker), doc)
        index["days"].append({"day": doc["day"], "segment": seg["n"], "cash": doc["cash"], "equity": doc["equity"],
                              "benchmark": doc["benchmark"], "fills": len(doc["fills"]),
                              "fees": round(sum((f["fee"] or 0.0 for f in doc["fills"]), 0.0), 6), "dividends": doc["dividends"],
                              "traded": round(sum((abs(f["quantity"] * f["price"]) for f in doc["fills"]), 0.0), 2),
                              "log": len(doc["log"])})
        index["days"].sort(key=lambda r: r["day"])
        index["totals"], index["statistics"], index["charts"] = summary(acct, index["days"])
        index["latest"], index["next_open"] = index["days"][-1]["day"], self.session.next_open.isoformat()
        _write(self.root, days_path(s.id, acct["id"], self.broker), index)
        _write(self.root, accounts_path(s.id, self.broker), self._accounts)
        return day, doc


def _account_of(doc: dict) -> dict:
    """The account a stored day left, as LiveSession resumes from it. A format 1 day has no open_orders: its orders_next."""
    waiting = doc["open_orders"] if "open_orders" in doc else [o for o in doc["orders_next"] if o.get("status", "open") == "open"]
    return {"cash": doc["cash"], "positions": [{k: p[k] for k in ("sid", "quantity", "avg_price", "price")} for p in doc["positions"]],
            "orders": waiting, "next_order_id": doc.get("next_order_id")}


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
          symbol: str | None = None, broker: str = SIM) -> dict:
    """{total, orders}: the account's fills, newest first, in the shape of a backtest's trades.csv rows.
    Reads only the day files the page needs (the days index counts each day's fills); a symbol filter reads every day with fills."""
    want = symbol.strip().upper() if symbol else None
    rows = [r for r in reversed(days) if r.get("fills")]
    out: list[dict] = []

    def of(r: dict) -> list[dict]:
        doc = read_day(root, strategy_id, account, date.fromisoformat(r["day"]), broker)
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


def replay(store, strategy: PaperStrategy, first: date, as_of: date) -> tuple[dict, list[str]]:
    """A backtest with paper rules from `first` up to as_of's open, nothing stored: ql admin live try. -> (engine/paper.py
    state, the log's lines). Not how an account trades (see Trader)."""
    from quantlab.engine.api import run_algorithm  # lazy: loads pandas
    with tempfile.TemporaryDirectory(prefix="ql-paper-") as tmp:
        run_dir = Path(tmp) / "run"
        r = run_algorithm(strategy.dir, store=store, start=first, end=as_of, paper=True, run_dir=run_dir,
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
