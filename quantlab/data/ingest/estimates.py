"""Analyst consensus estimates (estimates table): one snapshot saved every day.

analyst-estimates has no history dimension: each report period has only one row of the "current" consensus, and past
periods give
their final value. So the history is not stored, and starting from the go-live day we save the one we see each day: date
= the day fetched, known_date = the same day.
Only what is saved this way is point-in-time correct, and later we can study "how estimates get revised".

Call volume: one call per security, one each for quarterly and annual. Fetching the whole market every day is too much,
so it rotates: each trading day fetches 1/GROUPS of the securities,
one full pass every GROUPS trading days. DataPortal.estimates(on=D) gives the latest snapshot visible on day D.
Only periods whose period end is later than 120 days before the fetch day are stored (the one that just ended and future
ones); earlier periods hold "final values", not estimates.
"""
from datetime import date, timedelta

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.data.fmp import FmpClient

COLUMNS = list(TABLES["estimates"].columns)
GROUPS = 10                      # each security is fetched once every two weeks
# the endpoint returns by period end in descending order: the farthest future first. To reach the latest period, ask for
# a few more rows
LIMIT = {"Q": 16, "A": 6}
PERIOD = {"Q": "quarter", "A": "annual"}
KEEP_PAST_DAYS = 120


def fetch(fmp: FmpClient, symbols: dict[str, int], day: date) -> tuple[pd.DataFrame, list[str]]:
    """Today's consensus snapshots for these securities (quarterly and annual). Returns (rows of estimates, codes that
    could not be fetched). Two calls per security."""
    frames, failed = [], set()
    for freq in ("Q", "A"):
        params = [{"symbol": s, "period": PERIOD[freq], "limit": str(LIMIT[freq])} for s in symbols]
        for p, got in fmp.get_many("analyst-estimates", params):
            if got is None:
                failed.add(p["symbol"])
            elif got:
                frames.append(estimate_rows(symbols[p["symbol"]], freq, got, day))
    frames = [f for f in frames if len(f)]
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
    return out, sorted(failed)


def estimate_rows(sid: int, freq: str, rows: list[dict], day: date) -> pd.DataFrame:
    """One security's estimates of one frequency -> rows of the estimates table (date and known_date are both day). Pure
    function."""
    d = pd.DataFrame(rows)
    if d.empty or "date" not in d:
        return pd.DataFrame(columns=COLUMNS)
    num = lambda c: pd.to_numeric(d[c], errors="coerce") if c in d else pd.Series(float("nan"), index=d.index)   # noqa: E731
    out = pd.DataFrame({"sid": sid, "date": pd.Timestamp(day), "freq": freq,
                        "period_end": pd.to_datetime(d["date"], errors="coerce"),
                        "eps_avg": num("epsAvg"), "eps_high": num("epsHigh"), "eps_low": num("epsLow"),
                        "revenue_avg": num("revenueAvg"),
                        "n_analysts": num("numAnalystsEps").round().astype("Int32"), "known_date": pd.Timestamp(day)})
    keep = out["period_end"].notna() & (out["period_end"] >= pd.Timestamp(day - timedelta(days=KEEP_PAST_DAYS)))
    keep &= out[["eps_avg", "revenue_avg"]].notna().any(axis=1)
    return out[keep].drop_duplicates("period_end").sort_values("period_end")[COLUMNS].reset_index(drop=True)


def due(sids: list[int], turn: int) -> list[int]:
    """Which securities are up today: sid % GROUPS == turn % GROUPS."""
    return [s for s in sids if s % GROUPS == turn % GROUPS]
