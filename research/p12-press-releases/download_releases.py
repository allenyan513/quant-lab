"""
download_releases.py  (P12.1a - earnings press releases from SEC EDGAR)
========================================================================
When a US company reports its quarter it files a form 8-K with item 2.02
("Results of Operations"), and attaches the press release as exhibit 99.1.
Three kinds of request per company:
    submissions   the company's list of filings (one JSON, plus older pages)
    index page    one per 8-K: which file is exhibit 99.1
    exhibit       the press release itself: its text is extracted (tables of
                  numbers dropped) and saved; the raw HTML is not kept

    python download_releases.py sample     10 big companies, to look at
    caffeinate -i python -u download_releases.py > output_download_releases.log 2>&1

Companies: every CIK the monthly panel (P6) has as eligible from 2020-06 on.
Saves data/p12/releases/<cik>/<accession>.txt.gz and data/p12/releases.parquet
(one row per 8-K: dates, exhibit, length of its text). ~5,400 companies,
~110,000 releases, ~230,000 requests at 8 a second: ~9 hours, overnight.
"""

from __future__ import annotations

import gzip
import json
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pandas as pd
from bs4 import BeautifulSoup

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))
import edgar  # noqa: E402

PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
OUT = ROOT / "data" / "p12"
TEXTS = OUT / "releases"
FROM = "2020-06-01"
SAMPLE = ["AAPL", "MSFT", "NVDA", "JPM", "XOM", "JNJ", "WMT", "KO", "CAT", "NFLX"]
WORKERS = 8                                  # threads; edgar.py keeps the rate at 8 a second


def filings(cik: str) -> list[dict]:
    """The company's 8-Ks with item 2.02 since FROM, from the submissions JSON."""
    first = edgar.get(f"https://data.sec.gov/submissions/CIK{cik}.json")
    if first is None:
        return []
    s = json.loads(first)
    pages = [s["filings"]["recent"]]
    for f in s["filings"].get("files", []):      # older filings, one page each
        if f["filingTo"] >= FROM:
            body = edgar.get(f"https://data.sec.gov/submissions/{f['name']}")
            if body:
                pages.append(json.loads(body))
    rows = []
    for r in pages:
        for i, form in enumerate(r["form"]):
            if form == "8-K" and "2.02" in r["items"][i] and r["filingDate"][i] >= FROM:
                rows.append({"cik": cik, "accession": r["accessionNumber"][i], "filed": r["filingDate"][i],
                             "accepted": r["acceptanceDateTime"][i], "items": r["items"][i]})
    return rows


def exhibit(cik: str, accession: str) -> str | None:
    """The URL of exhibit 99.1 (else the first EX-99.x), from the filing's index page."""
    folder = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{accession.replace('-', '')}"
    page = edgar.get(f"{folder}/{accession}-index.html")
    if page is None:
        return None
    found = []
    for tr in BeautifulSoup(page, "html.parser").select("table.tableFile tr"):
        cells = tr.find_all("td")
        if len(cells) >= 4 and cells[3].get_text(strip=True).upper().startswith("EX-99"):
            a = cells[2].find("a")
            if a and a.get("href"):
                found.append((cells[3].get_text(strip=True).upper(), a["href"]))
    if not found:
        return None
    found.sort(key=lambda t: (t[0] != "EX-99.1", t[0]))
    href = found[0][1].replace("/ix?doc=", "")    # inline-XBRL viewer links point at the file
    return "https://www.sec.gov" + href if href.startswith("/") else f"{folder}/{href}"


def release_text(html: bytes) -> str:
    """Readable text: tables (the financial statements) and scripts dropped,
    whitespace tidied, lines without words removed."""
    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["table", "script", "style"]):
        tag.decompose()
    lines = (re.sub(r"\s+", " ", t).strip() for t in soup.get_text("\n").splitlines())
    return "\n".join(t for t in lines if len(re.findall(r"[A-Za-z]{2,}", t)) >= 3)


def one(row: dict) -> dict:
    path = TEXTS / row["cik"] / f"{row['accession']}.txt.gz"
    if path.exists():
        return {**row, **json.loads(gzip.decompress(path.read_bytes()).split(b"\n", 1)[0])}
    url = exhibit(row["cik"], row["accession"])
    body = edgar.get(url, keep=False) if url else None
    text = release_text(body) if body else ""
    meta = {"exhibit": url.rsplit("/", 1)[-1] if url else None, "chars": len(text)}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress((json.dumps(meta) + "\n" + text).encode()))
    return {**row, **meta}


def run(name: str, fn, jobs: list) -> list:
    """fn over jobs on WORKERS threads, with a progress line every 5%. A job
    that still fails after edgar.py's retries is reported and skipped (its
    result is None), not allowed to stop an overnight run; a re-run retries it."""
    print(f"\n--- {name}: {len(jobs):,} ---", flush=True)

    def safe(job):
        try:
            return fn(job)
        except Exception as e:                      # noqa: BLE001
            print(f"  FAILED {job if isinstance(job, str) else job['accession']}: {e}", flush=True)
            return None

    out, start, step = [], time.time(), max(1, len(jobs) // 20)
    with ThreadPoolExecutor(WORKERS) as pool:
        for i, r in enumerate(pool.map(safe, jobs), 1):
            out.append(r)
            if i % step == 0 or i == len(jobs):
                left = (time.time() - start) / i * (len(jobs) - i) / 60
                print(f"  {i:>7,} / {len(jobs):,}  ~{left:4.0f} min left | {edgar.progress()}", flush=True)
    return out


def main() -> None:
    p = pd.read_parquet(PANEL, columns=["ticker", "cik", "month", "eligible"])
    p = p[(p["month"] >= pd.Period(FROM[:7], "M")) & p["eligible"] & p["cik"].notna()]
    sample = len(sys.argv) > 1 and sys.argv[1] == "sample"
    if sample:
        p = p[p["ticker"].isin(SAMPLE)]
    ciks = sorted(p["cik"].unique())
    print(f"Companies (CIKs) eligible from {FROM[:7]} on: {len(ciks):,}")
    per_company = run("filing lists", filings, ciks)
    rows = [r for rs in per_company if rs for r in rs]
    print(f"\n8-Ks with item 2.02 since {FROM[:7]}: {len(rows):,} "
          f"({sum(1 for rs in per_company if rs):,} companies have at least one)")
    got = pd.DataFrame([r for r in run("press releases", one, rows) if r is not None])
    got["filed"] = pd.to_datetime(got["filed"])
    print(f"\nWith an exhibit 99: {got['exhibit'].notna().mean():.1%}; text length: median "
          f"{got['chars'].median():,.0f} characters; empty text: {(got['chars'] == 0).mean():.1%}")
    if sample:
        names = p.drop_duplicates("cik").set_index("cik")["ticker"]
        got["ticker"] = got["cik"].map(names)
        print("\nPer company:\n")
        print(got.groupby("ticker").agg(releases=("accession", "size"), with_exhibit=("exhibit", "count"),
                                        median_chars=("chars", "median"), first=("filed", "min"),
                                        last=("filed", "max")).to_string())
        r = got[got["ticker"] == "AAPL"].sort_values("filed").iloc[-1]
        text = gzip.decompress((TEXTS / r["cik"] / f"{r['accession']}.txt.gz").read_bytes()).decode()
        print(f"\nApple, filed {r['filed']:%Y-%m-%d} (accepted {r['accepted']}), {r['exhibit']} - the first lines:\n")
        print("\n".join(text.split("\n")[1:12]))
    else:
        OUT.mkdir(parents=True, exist_ok=True)
        got.to_parquet(OUT / "releases.parquet")
    print(f"\nDONE. {edgar.progress()}")


if __name__ == "__main__":
    main()
