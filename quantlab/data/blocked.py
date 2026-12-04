"""Is the data update stuck, and how to release it: the console's "Data is blocked" card (/api/data/blocked) and `ql admin data blocked`.

Plain SQL over data_checks, data_reviews and data_issues. Moved out of quality.py (which re-exports it) so the console doesn't import
pandas for it (2026-11-27, issue #268).
"""
from datetime import date

from quantlab.core import NY

# How to release each blocking check that failed. fix: review = judge item by item on the review page; wait = most
# likely FMP has not caught up yet, wait for the next scheduled retry;
# code = the data or the code itself is wrong, find out, fix, merge to main and rerun.
RELEASE: dict[str, tuple[str, str]] = {
    "calendar.matches_exchange": ("wait", ("Trading days in the data don't match the NYSE calendar. If FMP missed a day, wait for it; "
                                          "the next scheduled run retries. If it persists, the calendar is probably out of date: "
                                          "upgrade exchange_calendars, regenerate quantlab/data/nyse_calendar.json "
                                          "(uv run python -m quantlab.data.calendar) and merge to main")),
    "prices.has_day": ("wait", "SPY has no price for this day yet, most likely FMP is not complete; wait for the next scheduled retry"),
    "prices.coverage": ("wait", "Over 10% fewer securities have prices than the day before, most likely FMP is not complete; wait for the next scheduled retry. If it persists, check FMP's status"),
    "prices.fetch_failures": ("wait", "Too many securities could not be fetched, most likely FMP errors or rate limits; wait for the next scheduled retry"),
    "caps.coverage": ("wait", "Too many priced securities have no market cap, most likely FMP caps are not complete; wait for the next scheduled retry"),
    "keys.unique": ("code", "Duplicate primary keys: a bug in the code that writes data. Find the table, fix it, merge to main and rerun"),
    "known.not_null": ("code", "known_date is empty or not a trading day: a bug in the code that writes data. Fix it, merge to main and rerun"),
    # Since 2026-12-01 splits.consistent only warns (the stock is quarantined), so this entry describes older block rows only.
    "splits.consistent": ("review", "The raw price did not move by the split ratio. Check each price chart and mark it real or wrong; once all are reviewed, the next scheduled run goes through (the data itself is not changed)"),
    "quarantine.size": ("code", "Too many stocks would be quarantined in one update, which looks systematic (FMP or the update code). Read the first ones in the detail, find the cause, fix it, merge to main and rerun"),
}


def blocked(conn) -> dict | None:
    """Whether the data update is stuck right now, and where; None if not stuck.
    Looks at the latest checks written to data_checks (one update's checks are written in one transaction, same
    checked_at): a blocking check failed and nothing was committed means stuck.
    Returns day (the trading day the data should be updated to), attempts (times this day was not committed),
    first_failed_at, last_failed_at,
    checks (failed blocking ones: name, detail, fix, how, items; each item carries verdict (None if not judged) and
    issues
    (unhandled issues of the same security, such as a previously recorded pending split)), pending (number not yet
    judged)."""
    last = conn.execute("select max(checked_at) as t from data_checks").fetchone()["t"]
    if last is None:
        return None
    rows = conn.execute("select day, name, level, ok, detail, items, data_version from data_checks "
                        "where checked_at = %s order by id", (last,)).fetchall()
    bad = [r for r in rows if r["level"] == "block" and not r["ok"]]
    if not bad or any(r["data_version"] for r in rows):
        return None
    day = rows[0]["day"]
    tries = conn.execute("select count(distinct checked_at) as n, min(checked_at) as first from data_checks "
                         "where day = %s and data_version is null and level = 'block' and not ok", (day,)).fetchone()
    seen = {(r["kind"], r["sid"], r["day"]): r["verdict"] for r in conn.execute(
        "select kind, sid, day, verdict from data_reviews where kind = 'split'").fetchall()}
    sids = sorted({i["sid"] for r in bad for i in (r["items"] or [])})
    related: dict[int, list[dict]] = {}
    for x in conn.execute("select id, kind, sid, detail, created_at from data_issues where status = 'open' "
                          "and sid = any(%s) order by created_at, id", (sids,)).fetchall() if sids else []:
        related.setdefault(x["sid"], []).append(x)
    checks = []
    for r in bad:
        fix, how = RELEASE.get(r["name"], ("code", "No ready-made way to release: read the detail, find the cause, then fix it"))
        items = [{**i, "verdict": seen.get((i.get("kind"), i.get("sid"), date.fromisoformat(i["day"]))),
                  "issues": related.get(i["sid"], [])}
                 for i in (r["items"] or [])]
        checks.append({"name": r["name"], "detail": r["detail"], "fix": fix, "how": how, "items": items})
    pending = sum(1 for c in checks for i in c["items"] if i["verdict"] is None)
    return {"day": day, "attempts": int(tries["n"]), "first_failed_at": tries["first"], "last_failed_at": last,
            "checks": checks, "pending": pending}


def describe_blocked(b: dict | None) -> str:
    """A paragraph to print on the command line."""
    if b is None:
        return "Data is not blocked (the last check had no blocking failures, or it was committed)"
    when = lambda t: t.astimezone(NY).strftime("%m-%d %H:%M")          # noqa: E731
    lines = [(f"Data is blocked for {b['day']}: {b['attempts']} attempts not committed (first {when(b['first_failed_at'])}, "
             f"last {when(b['last_failed_at'])}, New York time). The data was not committed, so no result files will be written.")]
    for c in b["checks"]:
        lines += [f"  ✗ {c['name']}: {c['detail']}", f"    How to release: {c['how']}"]
        for i in c["items"]:
            state = {"real": "reviewed: real", "wrong": "reviewed: wrong"}.get(i["verdict"], "not reviewed")
            lines.append(f"    - {i.get('symbol') or '?'} (sid {i['sid']}) {i['day']} ratio {i['ratio']:g}: {state}")
            for x in i.get("issues", []):
                lines.append(f"      Open issue for the same security #{x['id']} {x['kind']} ({x['created_at']:%Y-%m-%d}): {x['detail']}")
    if b["pending"]:
        lines.append(f"{b['pending']} not reviewed yet: console Data → Review → Mismatched splits, "
                     f"or ql admin data review --kind split --symbol <symbol> --from <split day> --verdict real|wrong --by <name>")
    return "\n".join(lines)
