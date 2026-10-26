"""
check_releases.py  (P12.1b - can the earnings press releases be trusted?)
==========================================================================
No downloads: reads what download_releases.py saved, the cached EDGAR
filing lists, P6's monthly panel and P10's earnings announcements.

    python check_releases.py

    STEP 1  What was downloaded? Releases by year, exhibits found, empty texts
    STEP 2  Coverage: which study companies have a release, and who is missing?
    STEP 3  Are the dates right? Filing date vs P10's announcement date; the hour
    STEP 4  More than one per quarter? Which release belongs to which announcement
    STEP 5  The text: length, and how much of it is legal boilerplate

Saves data/p12/releases_checked.parquet: one row per release, with its
ticker, the matched announcement and the text measurements.
"""

from __future__ import annotations

import gzip
import json
import re
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
OUT = ROOT / "data" / "p12"
TEXTS = OUT / "releases"
SUBMISSIONS = ROOT / "data" / "edgar_cache" / "data.sec.gov" / "submissions"
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
ANNOUNCEMENTS = ROOT / "data" / "p10" / "announcements.parquet"
STUDY = (pd.Period("2021-01", "M"), pd.Period("2026-08", "M"))
MAX_AGE = 120                      # days, as P10: an older release is stale
MATCH = (-1, 3)                    # filed this many days before .. after the announcement
FOREIGN = {"6-K", "20-F", "40-F"}  # forms of foreign private issuers
# The HTML <title> often holds only the file name ('exhibit991.htm'): not text.
FILE_NAME = re.compile(r"\.html?\s*$", re.I)
BOILERPLATE = re.compile(r"forward-looking|safe harbor|private securities litigation reform act"
                         r"|non-gaap financial measure|undue reliance", re.I)

# What to notice, written AFTER running.
DOWNLOAD_NOTES = """\
  * 100,036 earnings 8-Ks from 4,838 companies, ~16,000 a year (2020 and
    2026 are part-years). The first run had 54 failed requests (a few
    companies' pages); the re-run fetched them all - 0 errors.
  * 98.7% have an exhibit 99. The 1.4% with no text are mostly those
    without one (1,259); 122 more have an exhibit that is all tables (e.g.
    a fund manager's assets-under-management figures).
  * A fifth of the exhibits are named freely, so finding them by the index
    page's TYPE column, not the file name, was necessary."""
COVER_NOTES = """\
  * 87% of eligible company-months have a release in the last 120 days;
    98% of large companies - similar to SUE's coverage in P10.
  * 530 companies never file one: 43 are foreign (they report on 6-K),
    and 410 of the rest are micro-caps - the investable universe is barely
    touched (2 large companies).
  * 163 companies start late. Some are real reorganisations with a new CIK
    (XOM: Exxon's new holding company, releases only from 2026-07); those
    lose their earlier history - missing data, not look-ahead."""
DATE_NOTES = """\
  * The dates agree with P10: 81% of releases are filed the same day as
    the announcement, 5% a day later, 1% a day earlier.
  * Most are filed AFTER the close (26% at 16:00-17:30, 33% in the evening):
    the market reads them the next day. The signal will use P10's rule -
    known from the close of the trading day after the filing date.
  * ~11% sit 2+ days away from any announcement: not quarterly results
    (STEP 4)."""
QUARTER_NOTES = """\
  * 92% of company-quarters have exactly one release.
  * The 12% not matched to an announcement are other news filed under item
    2.02: preliminary results (OESX, TMCI), restatements (SPIR, PRU),
    conference remarks (DHR at a January health-care conference). They are
    left out: the signal is the tone of the QUARTERLY release, comparable
    from quarter to quarter.
  * Kept: 87.4% of releases, one per announcement."""
TEXT_NOTES = """\
  * A typical release has ~2,300 words (5%: 900, 95%: 5,000).
  * About a fifth of it is legal text (forward-looking statements, safe
    harbor, non-GAAP definitions) - and that share GROWS, 18% in 2020 to 24%
    in 2026. Those paragraphs are full of 'risk', 'uncertain', 'loss': a
    word count on the raw text would read the lawyers, and would drift more
    negative every year. 12.2 removes them before scoring, and compares
    each release with the same company's previous one."""


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    r = pd.read_parquet(OUT / "releases.parquet")
    r["accepted"] = (pd.to_datetime(r["accepted"].str.replace("Z", ""), utc=True)
                     .dt.tz_convert("America/New_York").dt.tz_localize(None))
    p = pd.read_parquet(PANEL, columns=["cik", "ticker", "month", "eligible", "size_group"])
    # The ticker the company had in the month it filed (tickers change).
    tick = p[["cik", "month", "ticker"]].drop_duplicates(["cik", "month"])
    r["month"] = r["filed"].dt.to_period("M")
    r = r.merge(tick, on=["cik", "month"], how="left")
    last = p.sort_values("month").drop_duplicates("cik", keep="last").set_index("cik")["ticker"]
    r["ticker"] = r["ticker"].fillna(r["cik"].map(last))
    return r, p


# ===========================================================================
# STEP 1 - WHAT WAS DOWNLOADED?
# ===========================================================================
def downloaded(r: pd.DataFrame) -> None:
    banner("STEP 1 - WHAT WAS DOWNLOADED? RELEASES BY YEAR, EXHIBITS FOUND, EMPTY TEXTS")
    t = r.groupby(r["filed"].dt.year).agg(releases=("accession", "size"), companies=("cik", "nunique"),
                                         with_exhibit=("exhibit", lambda x: x.notna().mean()),
                                         empty_text=("chars", lambda x: (x == 0).mean()),
                                         median_chars=("chars", "median"))
    print(f"8-Ks with item 2.02, filed 2020-06 .. {r['filed'].max():%Y-%m-%d}: {len(r):,} from "
          f"{r['cik'].nunique():,} companies\n")
    print(t.to_string(formatters={"releases": "{:,}".format, "companies": "{:,}".format,
                                  "with_exhibit": "{:.1%}".format, "empty_text": "{:.1%}".format,
                                  "median_chars": "{:,.0f}".format}))
    ex = r["exhibit"].fillna("(none)").str.extract(r"(ex[-_]?99[-_.]?\d*|99[-_.]?\d)", flags=re.I)[0]
    print(f"\nExhibit file names that look like 99.x: {ex.notna().mean():.1%} (the rest are named freely, "
          f"e.g. '{r.loc[ex.isna() & r['exhibit'].notna(), 'exhibit'].iloc[0]}')")
    if DOWNLOAD_NOTES:
        print(f"\nWhat to notice:\n{DOWNLOAD_NOTES}")


# ===========================================================================
# STEP 2 - COVERAGE
# ===========================================================================
def forms(cik: str) -> set[str]:
    path = SUBMISSIONS / f"CIK{cik}.json.gz"
    if not path.exists():
        return set()
    body = gzip.decompress(path.read_bytes())
    return set() if body.startswith(b"\x00") else set(json.loads(body)["filings"]["recent"]["form"])


def coverage(r: pd.DataFrame, p: pd.DataFrame) -> None:
    banner("STEP 2 - COVERAGE: WHICH STUDY COMPANIES HAVE A RELEASE, AND WHO IS MISSING?")
    e = p[p["eligible"] & p["month"].between(*STUDY)].copy()
    e["month_end"] = e["month"].dt.to_timestamp(how="end").dt.normalize()
    m = pd.merge_asof(e.sort_values("month_end"), r[["cik", "filed"]].sort_values("filed"),
                      left_on="month_end", right_on="filed", by="cik", direction="backward")
    m["has"] = (m["month_end"] - m["filed"]).dt.days <= MAX_AGE
    t = m.groupby("size_group", observed=True)["has"].mean()
    t["all eligible"] = m["has"].mean()
    print(f"Eligible company-months {STUDY[0]} .. {STUDY[1]} with a release in the {MAX_AGE} days before\n"
          "the month's end:\n")
    print(t.to_string(float_format=lambda v: f"{v:.0%}"))

    # Who has none at all? Foreign companies report on 6-K, not 8-K.
    months = e.groupby("cik").size()
    none = months.index.difference(r["cik"].unique())
    with ProcessPoolExecutor(8) as pool:
        f = dict(zip(none, pool.map(forms, none, chunksize=50)))
    foreign = [c for c in none if f[c] & FOREIGN]
    big = e[e["cik"].isin(none)].groupby("cik")["size_group"].agg(lambda s: s.mode().iloc[0])
    print(f"\nEligible companies with NO 8-K item 2.02 at all: {len(none):,} of {months.size:,} "
          f"({months[none].sum() / months.sum():.1%} of company-months)")
    print(f"  file 6-K / 20-F / 40-F (foreign private issuers): {len(foreign):,}")
    print(f"  the rest: {len(none) - len(foreign):,}, by usual size: "
          + ", ".join(f"{k} {v}" for k, v in big.drop(foreign, errors="ignore").value_counts().items()))
    # Starts late: eligible from the start of the study, first release a year later.
    first_month = e.groupby("cik")["month"].min()
    first_release = r.groupby("cik")["filed"].min().dt.to_period("M")
    early = first_month[first_month == STUDY[0]].index
    late = first_release.reindex(early).dropna()
    late = late[late > STUDY[0] + 12]
    names = p.drop_duplicates("cik", keep="last").set_index("cik")["ticker"]
    print(f"\nEligible since {STUDY[0]} but first release only after {STUDY[0] + 12}: {len(late):,} companies.\n"
          f"The latest starters (a new CIK after a reorganisation, as Exxon's holding company, leaves\n"
          f"the earlier releases under an old CIK): "
          + ", ".join(f"{names[c]} ({late[c]})" for c in late.sort_values(ascending=False).index[:10]))
    if COVER_NOTES:
        print(f"\nWhat to notice:\n{COVER_NOTES}")


# ===========================================================================
# STEP 3 - ARE THE DATES RIGHT?
# ===========================================================================
def dates(r: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - ARE THE DATES RIGHT? FILING DATE VS P10'S ANNOUNCEMENT DATE; THE HOUR")
    a = pd.read_parquet(ANNOUNCEMENTS, columns=["symbol", "date"]).rename(columns={"symbol": "ticker",
                                                                                  "date": "announced"})
    a = a[a["announced"] >= "2020-05-01"].sort_values("announced")
    r = r.sort_values("filed")
    m = pd.merge_asof(r, a, left_on="filed", right_on="announced", by="ticker", direction="nearest")
    m["gap"] = (m["filed"] - m["announced"]).dt.days
    bins = [-10_000, -6, -2, -1, 0, 1, 3, 5, 10_000]
    labels = ["6+ days before", "2-5 before", "1 day before", "same day", "1 day after", "2-3 after",
              "4-5 after", "6+ after"]
    t = pd.cut(m["gap"], bins=bins, labels=labels).value_counts(normalize=True).reindex(labels)
    print("Filing date of each release minus the nearest earnings announcement date of\n"
          f"the same ticker in P10 ({m['announced'].notna().mean():.1%} of releases have one):\n")
    print(t.to_string(float_format=lambda v: f"{v:.1%}"))
    h = m["accepted"].dt.hour + m["accepted"].dt.minute / 60
    when = pd.cut(h, [0, 9.5, 16, 17.5, 24], right=False,
                  labels=["before the open (< 9:30)", "during trading", "16:00-17:30", "evening (17:30+)"])
    print("\nWhen EDGAR accepted the filing (New York time):\n")
    print(when.value_counts(normalize=True).reindex(when.cat.categories).to_string(
        float_format=lambda v: f"{v:.1%}"))
    if DATE_NOTES:
        print(f"\nWhat to notice:\n{DATE_NOTES}")
    return m


# ===========================================================================
# STEP 4 - MORE THAN ONE PER QUARTER?
# ===========================================================================
def quarters(m: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 4 - MORE THAN ONE PER QUARTER? WHICH RELEASE BELONGS TO WHICH ANNOUNCEMENT")
    per = m.groupby(["cik", m["filed"].dt.to_period("Q")]).size()
    print("Releases per company and calendar quarter:\n")
    print(per.clip(upper=3).value_counts(normalize=True).sort_index().rename(index={3: "3+"}).to_string(
        float_format=lambda v: f"{v:.1%}"))
    m["matched"] = m["gap"].between(*MATCH)
    # One release per announcement: the earliest matched one.
    first = m[m["matched"]].sort_values("filed").drop_duplicates(["ticker", "announced"]).index
    m["main"] = m.index.isin(first)
    print(f"\nMatched to an announcement (filed {MATCH[0]} .. +{MATCH[1]} days from it): {m['matched'].mean():.1%}; "
          f"kept as THE release of that announcement: {m['main'].mean():.1%}")
    extra = m[~m["matched"]]
    print(f"Not matched: {len(extra):,}. A sample of their first lines:\n")
    for _, row in extra.sample(6, random_state=1).iterrows():
        text = gzip.decompress((TEXTS / row["cik"] / f"{row['accession']}.txt.gz").read_bytes()).decode()
        lines = [t for t in text.split("\n")[1:] if not FILE_NAME.search(t)]
        line = (lines[:1] or [""])[0][:100]
        gap = "no announcement" if pd.isna(row["gap"]) else f"{row['gap']:+.0f} days"
        print(f"  {row['ticker']:<6} {row['filed']:%Y-%m-%d} ({gap}): {line}")
    if QUARTER_NOTES:
        print(f"\nWhat to notice:\n{QUARTER_NOTES}")
    return m


# ===========================================================================
# STEP 5 - THE TEXT
# ===========================================================================
def measure(job: tuple[str, str]) -> tuple[int, int, int]:
    """Characters, characters in boilerplate lines, words."""
    cik, acc = job
    text = gzip.decompress((TEXTS / cik / f"{acc}.txt.gz").read_bytes()).decode().split("\n", 1)
    body = text[1] if len(text) > 1 else ""
    lines = [t for t in body.split("\n") if not FILE_NAME.search(t)]
    body = "\n".join(lines)
    legal = sum(len(t) for t in lines if BOILERPLATE.search(t))
    return len(body), legal, len(body.split())


def text(m: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 5 - THE TEXT: LENGTH, AND HOW MUCH OF IT IS LEGAL BOILERPLATE")
    with ProcessPoolExecutor(8) as pool:
        got = list(pool.map(measure, zip(m["cik"], m["accession"]), chunksize=500))
    m[["text_chars", "legal_chars", "words"]] = np.array(got)
    m["legal_share"] = m["legal_chars"] / m["text_chars"].where(m["text_chars"] > 0)
    k = m[m["main"]]
    q = k[["words", "legal_share"]].quantile([0.05, 0.25, 0.5, 0.75, 0.95]).T
    print("The kept releases (one per announcement): words, and the share of characters\n"
          "in lines about forward-looking statements, safe harbor, non-GAAP measures:\n")
    print(q.to_string(formatters={c: (lambda v: f"{v:,.2f}") for c in q.columns}))
    by = k.groupby(k["filed"].dt.year)[["words", "legal_share"]].median()
    print("\nMedians by year:\n")
    print(by.to_string(formatters={"words": "{:,.0f}".format, "legal_share": "{:.0%}".format}))
    if TEXT_NOTES:
        print(f"\nWhat to notice:\n{TEXT_NOTES}")
    return m


def main() -> None:
    r, p = load()
    downloaded(r)
    coverage(r, p)
    m = dates(r)
    m = quarters(m)
    m = text(m)
    m.drop(columns=["month"]).to_parquet(OUT / "releases_checked.parquet")


if __name__ == "__main__":
    main()
