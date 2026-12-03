"""Fama-French factors (ff_factors table): from the Ken French library, the five factors (2x3), momentum and the
risk-free rate, monthly and daily.

This is the only data in the platform that does not come from FMP (confirmed by Allen 2026-11-20). For research and
evaluation only:
the table is visible=False, DataPortal cannot read it, and features and models cannot use it. Reason: French publishes
3-4 weeks late and rewrites history every year.

Source: 4 zips (five factors and momentum, each monthly and daily), one CSV in each. The CSV looks like this:
    a few lines of description
    ,Mkt-RF,SMB,HML,RMW,CMA,RF          <- header, starts with a comma
    196307,   -0.39,   -0.48, ...        <- monthly: 6-digit date (year, month); daily: 8 digits (year, month, day);
                                           unit is percent
    (blank line)
     Annual Factors: January-December   <- monthly files then have annual data (4-digit dates), not wanted
Parsing rules: the header is the latest line that starts with a comma; only rows whose date has 6 or 8 digits are kept.
-99.99 and -999 are missing.

Versions (as in statements): the first time a (freq, date) enters the store it is version 1; if French later rewrites
that row (any number differs),
add a row with version n+1, and known_date is the day the change was found. Old versions are never deleted or changed.

Updates: the daily update calls ingest on the first trading day of each week (also when the table does not exist yet,
which is the first backfill); `ql admin data french` can be run manually at any time.
Download, parse, compare with the latest version in the table; if nothing changed write nothing, and only write a new
version when something changed, archiving the raw CSV under raw/french/.
"""
import io
import re
import urllib.request
import zipfile
from collections.abc import Callable
from datetime import date

import numpy as np
import pandas as pd

from quantlab.contracts.schemas import TABLES

from . import Context

BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
# FILES = {                                                  # (freq, which group) -> file name
FILES = {
    ("M", "ff5"): "F-F_Research_Data_5_Factors_2x3_CSV.zip",
    ("M", "mom"): "F-F_Momentum_Factor_CSV.zip",
    ("D", "ff5"): "F-F_Research_Data_5_Factors_2x3_daily_CSV.zip",
    ("D", "mom"): "F-F_Momentum_Factor_daily_CSV.zip",
}
NAMES = {"Mkt-RF": "mkt_rf", "SMB": "smb", "HML": "hml", "RMW": "rmw", "CMA": "cma", "RF": "rf", "Mom": "mom"}
VALUES = ["mkt_rf", "smb", "hml", "rmw", "cma", "mom", "rf"]
COLUMNS = list(TABLES["ff_factors"].columns)
# START = pd.Timestamp("1963-07-01")                         # the five factors start here; the earlier part of momentum
# is not wanted
START = pd.Timestamp("1963-07-01")
MISSING = (-99.99, -999.0)
# REVISED_SHARE = 0.05                                       # one rewrite touching more than 5% of existing rows:
# record an issue for a human to look at
REVISED_SHARE = 0.05
TIMEOUT = 60
DATE_ROW = re.compile(r"^\s*(\d{8}|\d{6})\s*,")

# Fetcher = Callable[[str], bytes]                           # file name -> zip contents. Replaced with a fake in tests
Fetcher = Callable[[str], bytes]


def download(name: str) -> bytes:
    """Download one zip from the Ken French website."""
    req = urllib.request.Request(BASE + name, headers={"User-Agent": "quantlab"})
    with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
        return r.read()


def fetch(get: Fetcher = download) -> dict[str, str]:
    """CSV text of the 4 files: file name -> text. Has a side effect (download)."""
    out = {}
    for name in FILES.values():
        with zipfile.ZipFile(io.BytesIO(get(name))) as z:
            out[name] = z.read(z.namelist()[0]).decode("latin-1")
    return out


def parse(text: str) -> pd.DataFrame:
    """One CSV's text -> a table indexed by date (monthly: the last day of that month), with our column names, in
    decimal units. Pure function."""
    header, rows = None, []
    for line in text.splitlines():
        if line.startswith(","):
            header = [NAMES.get(h.strip(), h.strip()) for h in line.split(",")[1:]]
            continue
        m = DATE_ROW.match(line)
        if m is None or header is None:
            continue
        cells = [c.strip() for c in line.split(",")]
        if len(cells) - 1 != len(header):
            raise ValueError(f"French CSV row does not match the header: {line.strip()!r}")
        rows.append([cells[0], *[float(c) for c in cells[1:]]])
    if not rows:
        raise ValueError("French CSV has no data rows")
    d = pd.DataFrame(rows, columns=["raw", *header])
    monthly = d["raw"].str.len() == 6
    when = pd.to_datetime(d["raw"], format="%Y%m%d", errors="coerce")
    when[monthly] = pd.to_datetime(d.loc[monthly, "raw"], format="%Y%m") + pd.offsets.MonthEnd(0)
    values = d[header].mask(d[header].isin(MISSING)) / 100
    return values.set_index(pd.DatetimeIndex(when, name="date")).sort_index()


def factor_rows(texts: dict[str, str]) -> pd.DataFrame:
    """4 CSVs -> rows of ff_factors (without version, known_date). Five factors and momentum merged into one row per
    date, from 1963-07. Pure function."""
    out = []
    for freq in ("M", "D"):
        ff5 = parse(texts[FILES[(freq, "ff5")]])
        mom = parse(texts[FILES[(freq, "mom")]])[["mom"]]
        x = ff5.join(mom, how="left")
        x = x[x.index >= START].reset_index()
        x.insert(0, "freq", freq)
        out.append(x)
    return pd.concat(out, ignore_index=True)[["freq", "date", *VALUES]]


def new_versions(existing: pd.DataFrame, fresh: pd.DataFrame, day: date) -> tuple[pd.DataFrame, int]:
    """Compare with the latest version of each (freq, date) in the table, returning (rows to write, how many of them
    rewrite existing rows). Pure function.
    A newly seen date is version 1; any difference in the numbers (null and null count as equal) gives version n+1.
    known_date is always day."""
    known = pd.Timestamp(day)
    if existing.empty:
        return fresh.assign(version=1, known_date=known)[COLUMNS], 0
    latest = (existing.sort_values("version").drop_duplicates(["freq", "date"], keep="last")
              .assign(date=lambda t: pd.to_datetime(t["date"])))
    m = fresh.merge(latest, on=["freq", "date"], how="left", suffixes=("", "_old"), indicator=True)
    new = m["_merge"] == "left_only"
    a, b = m[VALUES].to_numpy(float), m[[f"{c}_old" for c in VALUES]].to_numpy(float)
    same = (np.isclose(a, b, rtol=0, atol=1e-12) | (np.isnan(a) & np.isnan(b))).all(axis=1)
    changed = ~new & ~same
    m["version"] = np.where(new, 1, m["version"].fillna(0).astype(int) + 1)
    out = m[new | changed].assign(known_date=known)
    out["version"] = out["version"].astype("int32")
    return out[COLUMNS].reset_index(drop=True), int(changed.sum())


def ingest(ctx: Context, get: Fetcher = download) -> None:
    """Download, compare, write a new version. If nothing changed write nothing (and archive nothing). If the rewritten
    rows exceed 5% of existing: record issue ff_revised."""
    texts = fetch(get)
    fresh = factor_rows(texts)
    preview = ctx.txn.preview()
    existing = preview.read("ff_factors") if preview.has("ff_factors") else pd.DataFrame(columns=COLUMNS)
    rows, changed = new_versions(existing, fresh, ctx.day)
    if rows.empty:
        ctx.log(f"Fama-French: no change (monthly to {_last(fresh, 'M')}, daily to {_last(fresh, 'D')})")
        return
    ctx.txn.raw("ken-french", [{"file": f, "text": t} for f, t in texts.items()], source="french")
    ctx.write("ff_factors", rows)
    old = existing.drop_duplicates(["freq", "date"]).shape[0]
    if old and changed / old > REVISED_SHARE:
        ctx.issue("ff_revised", None, rows=changed, share=round(changed / old, 3))
    ctx.log(f"Fama-French: wrote {len(rows):,} rows ({changed:,} rewritten); monthly to {_last(fresh, 'M')}, "
            f"daily to {_last(fresh, 'D')}")


def due(day: date, prev_session: date, has_table: bool) -> bool:
    """Whether to fetch on this day of the daily update: the table does not exist yet, or day is the first trading day
    of this week."""
    return not has_table or prev_session.isocalendar()[:2] != day.isocalendar()[:2]


def _last(fresh: pd.DataFrame, freq: str) -> str:
    d = fresh.loc[fresh["freq"] == freq, "date"]
    return str(d.max().date()) if len(d) else "—"
