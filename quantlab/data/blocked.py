"""Is the data update stuck, and how to release it: `ql admin data blocked`.

Reads the files beside the data (quantlab/data/notes.py): jobs/checks/<day>.json, reviews.csv, jobs/issues.json (2026-12-14, before
database tables). Kept apart from quality.py (which re-exports it) so it does not import pandas.
"""
import csv
import io
from datetime import date, datetime

from quantlab.core import NY
from quantlab.data import notes

# How to release each blocking check that failed. fix: review = judge item by item with ql data review; wait = most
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
    "splits.consistent": ("review", "The raw price did not move by the split ratio. Judge each one with ql data review (real lets it through, wrong leaves the split out of the data); then run the update again"),
    "caps.suspects": ("review", "Suspect market caps nobody has judged. Judge each one with ql data review (wrong leaves it out of every read); then run the update again"),
    "prices.suspects": ("review", "Suspect prices nobody has judged. Judge each one with ql data review (wrong leaves it out of every read); then run the update again"),
    "dividends.suspects": ("review", "Dividends at or above the close before their ex-date nobody has judged. Judge each one with ql data review (wrong: not paid, not in total returns); then run the update again"),
}


def blocked(settings) -> dict | None:
    """Whether the data update is stuck right now, and where; None if not stuck.
    Looks at the latest update's checks (the last try in jobs/checks/<day>.json for the day jobs/checks/last.json names):
    a blocking check failed and nothing was committed means stuck.
    Returns day (the trading day the data should be updated to), attempts (times this day was not committed),
    first_failed_at, last_failed_at,
    checks (failed blocking ones: name, detail, fix, how, items; each item carries verdict (None if not judged) and
    issues (open issues of the same security, such as a previously recorded pending split)), pending (number not yet
    judged)."""
    last = notes.read_json(settings, "jobs/checks/last.json")
    if not last:
        return None
    tries = notes.read_json(settings, f"jobs/checks/{last['day']}.json", default=[])
    if not tries:
        return None
    latest = tries[-1]
    bad = [c for c in latest["checks"] if c["level"] == "block" and not c["ok"]]
    if not bad or latest["data_version"]:
        return None
    failed = [t for t in tries if not t["data_version"] and any(c["level"] == "block" and not c["ok"] for c in t["checks"])]
    reviews = notes.read_bytes(settings, "reviews.csv")
    seen = {(r["kind"], int(r["sid"]), r["day"]): r["verdict"]
            for r in csv.DictReader(io.StringIO(reviews.decode()))} if reviews else {}
    related: dict[int, list[dict]] = {}
    for x in notes.read_json(settings, "jobs/issues.json", default=[]):
        if x["status"] == "open" and x.get("sid") is not None:
            related.setdefault(x["sid"], []).append(x)
    checks = []
    for c in bad:
        fix, how = RELEASE.get(c["name"], ("code", "No ready-made way to release: read the detail, find the cause, then fix it"))
        items = [{**i, "verdict": seen.get((i.get("kind"), i.get("sid"), str(i.get("day")))),
                  "issues": related.get(i.get("sid"), [])}
                 for i in (c["items"] or [])]
        checks.append({"name": c["name"], "detail": c["detail"], "fix": fix, "how": how, "items": items})
    pending = sum(1 for c in checks for i in c["items"] if i["verdict"] is None)
    return {"day": date.fromisoformat(last["day"]), "attempts": len(failed),
            "first_failed_at": datetime.fromisoformat(failed[0]["checked_at"]),
            "last_failed_at": datetime.fromisoformat(latest["checked_at"]), "checks": checks, "pending": pending}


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
            what = f"ratio {i['ratio']:g}" if "ratio" in i else i.get("reason", "")
            lines.append(f"    - {i.get('symbol') or '?'} (sid {i['sid']}) {i['day']} {what}: {state}")
            for x in i.get("issues", []):
                lines.append(f"      Open issue for the same security #{x['id']} {x['kind']} ({x['created_at'][:10]}): {x['detail']}")
    if b["pending"]:
        lines.append(f"{b['pending']} not reviewed yet: uv run ql data review")
    return "\n".join(lines)
