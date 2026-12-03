"""A strategy's Paper trade tab (quantlab/paper.py, 2026-12-02): its accounts, the days stored, the statistics so far, and last night's runs.

    GET  /api/team/strategies/{name}/paper?account=a1   {strategy, enabled (paper_trade.enabled in this site's config.json),
                                         accounts (paper/<name>/index.json: every account, newest last, with its segments; [] if none),
                                         account (the one shown: ?account=, else the running one, else the newest; null if none),
                                         days (that account's days index rows), latest (its newest day file: positions, fills,
                                         orders_next, log), next_open, totals {trading_days, fills, fees, dividends} and
                                         statistics (Total Return, Sharpe Ratio, Max Drawdown, Benchmark Return ...: computed each night by
                                         paper.summary, kept in the days index), charts {Equity: {Strategy, Benchmark}} (growth of 1 since
                                         the night before the account's first day), short_history (fewer than SHORT trading days: the statistics mean little yet),
                                         nights (the latest job_runs of product paper:<name>, newest first)}
    GET  /api/team/strategies/{name}/paper/{account}/{day}   paper/<name>/<account>/<day>.json exactly as written; 404 if none

Reads only small JSON files (and job_runs); no data libraries.
"""
import re
from datetime import date

from fastapi import APIRouter, HTTPException

from quantlab import paper
from quantlab.core import runs
from quantlab.engine import strategy_config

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


def curve(account: dict, days: list[dict]) -> dict:
    """{Strategy, Benchmark}: growth of 1 since the account's start, [[day, value], ...] (the night before the first day is 1)."""
    cash = account.get("cash")
    marks = [r for r in days if r.get("benchmark") is not None]
    base = marks[0]["benchmark"] if marks else None
    return {"Strategy": [[r["day"], round(r["equity"] / cash, 6)] for r in days] if cash else [],
            "Benchmark": [[r["day"], round(r["benchmark"] / base, 6)] for r in marks] if base else []}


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
        charts = {"Equity": curve(acct, days)} if acct else {}
        with connect() as conn:
            nights = runs.search(conn, f"paper:{name}", limit=NIGHTS)
        return plain({"strategy": name, "enabled": _enabled(p, name), "accounts": accounts,
                      "account": acct["id"] if acct else None, "days": days, "latest": latest,
                      "next_open": (index or {}).get("next_open"), "totals": (index or {}).get("totals") or {},
                      "statistics": (index or {}).get("statistics") or {}, "charts": charts,
                      "short_history": bool(acct) and ((index or {}).get("totals") or {}).get("trading_days", 0) < SHORT,
                      "nights": nights})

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
