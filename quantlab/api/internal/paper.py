"""A strategy's Paper trade tab (quantlab/live/paper.py, 2026-12-02): its accounts, the days stored, the statistics so far, and last night's runs.

    GET  /api/team/strategies/{name}/paper?account=a1   {strategy, enabled (paper_trade.enabled in this site's config.json),
                                         accounts (paper/<name>/index.json: every account, newest last, with its segments; [] if none),
                                         account (the one shown: ?account=, else the running one, else the newest; null if none),
                                         days (that account's days index rows), latest (its newest day file: positions, fills,
                                         orders_next, log), next_open, totals {trading_days, fills, fees, dividends} and
                                         statistics (Total Return, Sharpe Ratio, Max Drawdown, Benchmark Return ...: computed each night by
                                         paper.summary, kept in the days index), charts {Equity: {Strategy, Benchmark}, Drawdown: {Strategy}}
                                         (engine/statistics.summarize, the same shapes as GET /backtests/{id}/charts), short_history (fewer than SHORT trading days: the statistics mean little yet),
                                         nights (the latest job_runs of product paper:<name>, newest first)}
    GET  /api/team/strategies/{name}/paper/{account}/orders?limit=&offset=&symbol=   the account's fills, newest first, shaped like
                                         GET /backtests/{id}/orders: {total, orders: [{day, symbol, quantity, price, fee, tag}]}
    GET  /api/team/strategies/{name}/paper/{account}/log?tail=500   the account's log, day file by day file, shaped like
                                         GET /backtests/{id}/log: {total, lines}
    GET  /api/team/strategies/{name}/paper/{account}/{day}   paper/<name>/<account>/<day>.json exactly as written; 404 if none

Reads only small JSON files (and job_runs); no data libraries.
"""
import re
from datetime import date
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query

from quantlab.core import runs
from quantlab.engine import strategy_config
from quantlab.live import paper

from .common import plain
from .results import data_root
from .team import _check

SHORT = 60                           # trading days: under this the tab says "short history" next to the statistics
NIGHTS = 10
ACCOUNT = re.compile(r"^a\d{1,4}$")


def _enabled(p, name: str) -> bool | None:
    try:
        return strategy_config.load(p.strategies_root / name).paper_trade.enabled
    except strategy_config.ConfigError:
        return None


def _pick(accounts: list[dict], want: str | None) -> dict | None:
    if want is not None:
        got = next((a for a in accounts if a["id"] == want), None)
        if got is None:
            raise HTTPException(404, f"no paper account {want}")
        return got
    return paper.running({"accounts": accounts}) or (accounts[-1] if accounts else None)


def build(connect, settings, p):
    router = APIRouter(prefix="/team")

    @router.get("/strategies/{name}/paper")
    def account(name: str, account: str | None = None):
        _check(name)
        if account is not None and not ACCOUNT.match(account):
            raise HTTPException(400, "Bad account id")
        root = data_root(p)
        accounts = (paper.read_accounts(root, name) or {}).get("accounts", [])
        acct = _pick(accounts, account)
        index = paper.read_days(root, name, acct["id"]) if acct else None
        days = (index or {}).get("days", [])
        latest = paper.read_day(root, name, acct["id"], date.fromisoformat(days[-1]["day"])) if days else None
        with connect() as conn:
            nights = runs.search(conn, f"paper:{name}", limit=NIGHTS)
        return plain({"strategy": name, "enabled": _enabled(p, name), "accounts": accounts,
                      "account": acct["id"] if acct else None, "days": days, "latest": latest,
                      "next_open": (index or {}).get("next_open"), "totals": (index or {}).get("totals") or {},
                      "statistics": (index or {}).get("statistics") or {}, "charts": (index or {}).get("charts") or {},
                      "short_history": bool(acct) and ((index or {}).get("totals") or {}).get("trading_days", 0) < SHORT,
                      "nights": nights})

    def _days(name: str, account: str) -> list[dict]:
        _check(name)
        if not ACCOUNT.match(account):
            raise HTTPException(400, "Bad account id")
        index = paper.read_days(data_root(p), name, account)
        if index is None:
            raise HTTPException(404, f"{name} has no paper account {account}")
        return index.get("days", [])

    @router.get("/strategies/{name}/paper/{account}/orders")
    def orders(name: str, account: str, limit: Annotated[int, Query(ge=1, le=5000)] = 100,
               offset: Annotated[int, Query(ge=0)] = 0, symbol: str | None = None):
        return paper.fills(data_root(p), name, account, _days(name, account), limit, offset, symbol)

    @router.get("/strategies/{name}/paper/{account}/log")
    def log(name: str, account: str, tail: Annotated[int, Query(ge=1, le=200000)] = 500):
        return paper.log_tail(data_root(p), name, account, _days(name, account), tail)

    @router.get("/strategies/{name}/paper/{account}/{day}")
    def day_file(name: str, account: str, day: date):
        _check(name)
        if not ACCOUNT.match(account):
            raise HTTPException(400, "Bad account id")
        try:
            return paper.read_day(data_root(p), name, account, day)
        except FileNotFoundError:
            raise HTTPException(404, f"{name} account {account} has no day {day}") from None

    return router
