"""
coverage.py  (P16.0 - before 2021, which large companies does FMP not have?)
=============================================================================
P6 cut the study at 2021 because FMP has almost no company that died before
2020 (exit rate ~0% for 2004-2019). Taking SUE back to 2008 needs to know how
big that hole is among LARGE companies, the only ones the $10B+ strategy holds.
The yardstick is the S&P 500: its members at each year end are the large
companies of that time, dead or alive.

    python coverage.py > output_coverage.log

Inputs (downloaded once into data/p16/raw/, the commands are in the log):
  * sp500_components.csv - fja05680/sp500 on GitHub: the full member list on
    every change date since 1996. A ticker later reused by another company
    carries the month it ended: "LEH-200809".
  * sp500_ticker_start_end.csv - same repo: each ticker's first / last day in
    the index (a rename shows as one ticker ending the day another starts).
  * wiki_sp500_2025-05.html - Wikipedia "List of S&P 500 companies",
    revision 1292523673 (2025-05-27; the current page dropped the table):
    every change with the removed company's NAME and the REASON.
  * data/p6/monthly_prices.parquet - P6's months back to 2003, built from FMP.

    STEP 1  Members at each year end, 2007-2020
    STEP 2  How many of them P6 has at that month end (by ticker, then rename)
    STEP 3  The members P6 lacks: does FMP have them at all? (one call each)
    STEP 4  Who is in the hole: names and reasons where Wikipedia has them
    STEP 5  What the hole means for SUE at $10B+

No change to qf's store; FMP calls go through qf's Client (rate limit, cache,
bandwidth ledger) and are cached in data/qf_cache/fmp/.
"""

from __future__ import annotations

import re
import sys
from html.parser import HTMLParser
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
from qf.data.fmp import Client  # noqa: E402

RAW = ROOT / "data" / "p16" / "raw"
P6 = ROOT / "data" / "p6"
YEARS = range(2007, 2021)
FIRST, LAST = pd.Timestamp("2008-01-01"), pd.Timestamp("2020-12-31")
LARGE = 1e10

pd.set_option("display.width", 200)
pd.set_option("display.max_rows", 200)


def step(n, title):
    print(f"\n{'=' * 78}\nSTEP {n} - {title}\n{'=' * 78}")


# -- inputs ---------------------------------------------------------------------
class _Table(HTMLParser):
    """The <table id="changes"> of the Wikipedia page, as rows of cell text."""

    def __init__(self):
        super().__init__()
        self.on, self.depth, self.rows, self.cell = False, 0, [], None

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if dict(attrs).get("id") == "changes":
                self.on = True
            if self.on:
                self.depth += 1
        elif self.on and tag == "tr":
            self.rows.append([])
        elif self.on and tag in ("td", "th"):
            self.cell = ""
            self.span = int(dict(attrs).get("colspan", 1))

    def handle_endtag(self, tag):
        if self.on and tag == "table":
            self.depth -= 1
            self.on = self.depth > 0
        elif self.on and tag in ("td", "th") and self.cell is not None:
            self.rows[-1] += [re.sub(r"\[\d+\]|\s+", " ", self.cell).strip()] * self.span
            self.cell = None

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data


def wiki_changes() -> pd.DataFrame:
    t = _Table()
    t.feed((RAW / "wiki_sp500_2025-05.html").read_text())
    rows = [r for r in t.rows if len(r) == 6 and re.match(r"[A-Z][a-z]+ \d{1,2}, \d{4}", r[0])]
    df = pd.DataFrame(rows, columns=["date", "added", "added_name", "removed", "removed_name", "reason"])
    df["date"] = pd.to_datetime(df["date"], format="%B %d, %Y")
    return df


def members() -> pd.DataFrame:
    df = pd.read_csv(RAW / "sp500_components.csv", parse_dates=["date"])
    return df.sort_values("date")


def at(comp: pd.DataFrame, day: pd.Timestamp) -> list[str]:
    return comp[comp["date"] <= day].iloc[-1]["tickers"].split(",")


def base(t: str) -> str:
    """'LEH-200809' -> 'LEH'; FMP writes BRK.B as BRK-B."""
    t = re.sub(r"-\d{6}$", "", t)
    return t.replace(".", "-")


def kind(reason: str) -> str:
    r = reason.lower()
    if re.search(r"bankrupt|chapter 11|insolven|receivership|seized|fdic|nationaliz|delist", r):
        return "failed"
    if re.search(r"acqui|merg|bought|purchas|takeover|buyout|taken private|privat", r):
        return "acquired"
    if re.search(r"spin|split", r):
        return "spun off"
    if re.search(r"market cap|capitali[sz]ation|index|float|share count|domicile|reincorporat|relocat|moved", r):
        return "demoted / other index"
    return "other / not stated"


def main():
    comp = members()
    changes = wiki_changes()
    p6 = pd.read_parquet(P6 / "monthly_prices.parquet", columns=["month", "symbol", "mcap", "cik", "delist"])
    by_month = {m: set(g) for m, g in p6.groupby("month")["symbol"]}

    # ticker renames inside the index: one ticker ends the same day another starts
    se = pd.read_csv(RAW / "sp500_ticker_start_end.csv", parse_dates=["start_date", "end_date"])
    starts = se.groupby("start_date")["ticker"].apply(list)
    removed_days = set(zip(changes["date"], changes["removed"]))
    renamed = {}
    for _, r in se.dropna(subset=["end_date"]).iterrows():
        new = [t for t in starts.get(r.end_date, []) if t != r.ticker]
        if len(new) == 1 and (r.end_date, r.ticker) not in removed_days:
            renamed[r.ticker] = new[0]

    def later_names(t):
        seen, out = set(), []
        while t in renamed and t not in seen:
            seen.add(t)
            t = renamed[t]
            out.append(t)
        return out

    # ------------------------------------------------------------------------
    step(1, "Members at each year end, 2007-2020")
    print("Source: fja05680/sp500, 'S&P 500 Historical Components & Changes.csv' and\n"
          "'sp500_ticker_start_end.csv' (raw.githubusercontent.com, 2026-10-28);\n"
          "Wikipedia oldid=1292523673 for the change log with names and reasons.")
    print(f"\nWikipedia change log: {len(changes)} rows, {changes.date.min():%Y-%m-%d} .. {changes.date.max():%Y-%m-%d}; "
          f"ticker renames found inside the index: {len(renamed)}")

    # ------------------------------------------------------------------------
    step(2, "How many members P6 has at that month end")
    print("Match: the member's ticker has a P6 row in that month; otherwise any later\n"
          "ticker of the same company (rename inside the index) has one - P6 files a\n"
          "company's whole history under its LATEST ticker.\n")
    rows, missing_members = [], []
    for y in YEARS:
        day = pd.Timestamp(f"{y}-12-31")
        here = by_month.get(pd.Period(f"{y}-12", "M"), set())
        mem = at(comp, day)
        direct = [t for t in mem if base(t) in here]
        via = [t for t in mem if base(t) not in here and any(base(n) in here for n in later_names(t))]
        miss = [t for t in mem if t not in direct and t not in via]
        missing_members += [(y, t) for t in miss]
        big = p6[(p6.month == pd.Period(f"{y}-12", "M")) & (p6.mcap >= LARGE)]
        rows.append({"year end": y, "members": len(mem), "P6 by ticker": len(direct), "via rename": len(via),
                     "missing": len(miss), "coverage %": round(100 * (len(direct) + len(via)) / len(mem), 1),
                     "P6 $10B+ that month": len(big)})
    cov = pd.DataFrame(rows).set_index("year end")
    print(cov.to_string())

    # ------------------------------------------------------------------------
    step(3, "The members P6 lacks: does FMP have them at all?")
    print("One call per missing ticker: FMP's daily prices 2007-12 .. 2020-12 for the\n"
          "ticker, and for ticker + 'Q' (a bankrupt company's over-the-counter ticker)\n"
          "when the first is empty. A member counts as 'FMP has it' when FMP has a\n"
          "price for it in that December. Those P6 left out ON PURPOSE or by a known\n"
          "bug are told apart with FMP's profile: domiciled abroad (P6 keeps US only -\n"
          "Medtronic, Aon) or a blank reporting currency (#30 - ConocoPhillips).\n")
    fmp = Client()
    miss = pd.DataFrame(missing_members, columns=["year", "ticker"])
    series, profile = {}, {}
    for t in sorted(miss.ticker.unique()):
        for sym in (base(t), base(t) + "Q"):
            data = fmp.get("historical-price-eod/light", symbol=sym, **{"from": "2007-12-01", "to": "2020-12-31"})
            if data:
                series[t] = (sym, {d["date"][:7] for d in data})
                if sym == base(t):
                    p = fmp.get("profile", symbol=sym)
                    profile[t] = p[0] if p else {}
                break

    def why(r):
        sym, months = series.get(r.ticker, ("", set()))
        if f"{r.year}-12" not in months:
            return "FMP has nothing"
        p = profile.get(r.ticker, {})
        if p.get("country") not in (None, "", "US"):
            return "FMP has it - abroad"
        if not p.get("currency"):
            return "FMP has it - no currency (#30)"
        return "FMP has it - other"

    miss["why"] = miss.apply(why, axis=1)
    miss["fmp_symbol"] = miss.ticker.map(lambda t: series.get(t, ("",))[0])
    t = miss.pivot_table(index="year", columns="why", values="ticker", aggfunc="size").fillna(0).astype(int)
    cov = cov.join(t)
    cov["FMP hole %"] = (100 * cov["FMP has nothing"] / cov["members"]).round(1)
    print(cov.drop(columns=["P6 by ticker", "via rename"]).to_string())
    print(f"\nFMP: {fmp.summary()}")
    print("\n'FMP has it - other' (P6 dropped them for another reason, or my ticker match\n"
          "missed a rename) - each ticker once, with FMP's name today:")
    oth = miss[miss.why == "FMP has it - other"].drop_duplicates("ticker")
    print(", ".join(f"{r.ticker} ({profile.get(r.ticker, {}).get('companyName', '?')})" for r in oth.itertuples()))

    # ------------------------------------------------------------------------
    step(4, "Who is in the hole")
    print("Names and reasons come from Wikipedia's change log, which is a SELECTED list:\n"
          "complete from about 2015, thin before (8 removals listed for 2008, though\n"
          "Bear Stearns, Washington Mutual, Merrill Lynch, Fannie Mae and Freddie Mac\n"
          "all left that year). A hole ticker with no entry is shown without a name.\n")
    rem = changes[(changes.date >= FIRST) & (changes.date <= LAST) & (changes.removed != "")].copy()
    rem["kind"] = rem["reason"].map(kind)
    hole = miss[miss.why == "FMP has nothing"]
    first = hole.groupby("ticker").year.agg(["min", "max"]).rename(columns={"min": "missing from", "max": "missing to"})
    first["key"] = [base(t) for t in first.index]
    named = rem.assign(key=rem.removed.map(base)).drop_duplicates("key", keep="last").set_index("key")
    first = first.join(named[["date", "removed_name", "kind", "reason"]], on="key")
    print(f"Tickers in the hole at some year end: {len(first)}; with a Wikipedia entry: {first.removed_name.notna().sum()}")
    print("\nBy reason (those with an entry):")
    print(first.kind.value_counts().to_string())
    print("\nIn the hole at the 2007 year end (the start of a 2008 backtest), all of them:")
    x = first[first["missing from"] == 2007].sort_values("date")
    print(x[["missing to", "date", "removed_name", "kind"]].to_string(max_colwidth=40))

    # ------------------------------------------------------------------------
    step(5, "What the hole means for SUE at $10B+")
    print(cov[["members", "coverage %", "FMP has nothing", "FMP hole %", "P6 $10B+ that month"]].to_string())
    print("\nA member FMP has nothing on is a company that LEFT the market later (bought,\n"
          "failed, or merged away); while it is missing, a backtest's large-company\n"
          "universe holds only the companies that survived. The P6 filter gaps (abroad,\n"
          "#30) are the same in every year, so they shrink the universe but do not\n"
          "bias it toward survivors.")
    out = ROOT / "data" / "p16"
    miss.to_parquet(out / "sp500_members_missing.parquet")
    first.to_parquet(out / "fmp_hole.parquet")
    print(f"\nSaved: data/p16/sp500_members_missing.parquet ({len(miss)} rows), data/p16/fmp_hole.parquet ({len(first)})")


if __name__ == "__main__":
    main()
