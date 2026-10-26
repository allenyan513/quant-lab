"""
tone.py  (P12.2a - the tone of each earnings press release, and its change)
============================================================================
No downloads: reads the releases 12.1 saved, the Loughran-McDonald master
dictionary (data/reference/lm, from sraf.nd.edu), P6's monthly panel and
P10's earnings announcements.

    python tone.py

    STEP 1  The dictionary: which words count as negative, positive, uncertain
    STEP 2  Cleaning: keep management's own words, drop the legal sections
    STEP 3  The score: net tone of each release; which words drive it
    STEP 4  Level or change? How much of tone is the company's fixed style
    STEP 5  Is tone just the numbers again? Tone vs SUE, revenue surprise, EAR

The score, for the narrative part of one release:
    tone = (positive - negative words) per 100 words
    a positive word with 'no / not / never / ...n't' in the 3 words before
    it does not count (LM 2011). LOSS, LOSSES, GAIN, GAINS are left out:
    in a press release they mostly name a line ('net loss per share'), so
    they say whether the company made money, not how management sounds
    (STEP 3 shows the difference). Fewer than 100 narrative words = no score.
    Not (pos - neg) / (pos + neg): 5% of releases have 5 or fewer hits, and
    a release with no positive hit scored -1.00 at any length (OppFi's 'Record
    Quarterly Revenue, Net Income' - STEP 3, first run).
The change: tone minus the same company's previous release (30-200 days
before), and minus the release of the same quarter a year earlier.

Saves data/p12/tone.parquet: one row per kept release (12.1's 'main'), with
the word counts, tone, both changes, and tone left over after the numbers.
"""

from __future__ import annotations

import gzip
import re
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
OUT = ROOT / "data" / "p12"
TEXTS = OUT / "releases"
DICTIONARY = ROOT / "data" / "reference" / "lm" / "LM_MasterDictionary_1993-2025.csv"
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
SIGNALS = ROOT / "data" / "p10" / "announcement_signals.parquet"
LISTS = ["Negative", "Positive", "Uncertainty", "Litigious"]
MIN_WORDS = 100                   # narrative words needed for a score
NEGATORS = {"NO", "NOT", "NONE", "NEITHER", "NEVER", "NOBODY"}
ACCOUNTING = {"LOSS", "LOSSES", "GAIN", "GAINS"}  # line-item names, counted apart
WINDOW = 3                        # words before a positive word checked for a negator
PREVIOUS = (30, 200)              # days back to 'the previous release'
YEAR_AGO = (300, 430)             # days back to 'the same quarter last year'

FILE_NAME = re.compile(r"\.html?\s*$", re.I)
# A line with any of these is legal text wherever it sits (as 12.1 STEP 5).
LEGAL = re.compile(r"forward-looking|safe harbor|private securities litigation reform act"
                   r"|non-gaap financial measure|undue reliance|differ materially|cause actual results"
                   r"|risks and uncertainties|cautionary statement", re.I)
FORWARD = re.compile(r"forward-looking|safe harbor|private securities litigation reform act|differ materially"
                     r"|cause actual results", re.I)
# Headings that open a section which is not management talking about the
# quarter: everything under them is dropped until the next other heading.
SECTION = re.compile(r"^\W*(about [A-Z]|forward[- ]looking|cautionary|safe harbor|important (information|notice)"
                     r"|(use of |about |discussion of |note on |note regarding )?non-gaap|reconciliation"
                     r"|definitions?\b|conference call|webcast|earnings call|investor (relations|contact)"
                     r"|media (contact|relations)|contacts?\b|source:|for more information|notes? to"
                     r"|supplemental)", re.I)
# Lines that are housekeeping wherever they sit: call details, copyright,
# table captions, web and e-mail addresses.
ADMIN = re.compile(r"conference call|webcast|live stream|replay|dial-in|all rights reserved|trademark"
                   r"|\(in (millions|thousands)|except (for )?(per[- ]share|share)|www\.|https?://|@\w", re.I)
GARBAGE = re.compile(r"/Type\s*/|endobj|/Filter\s*/FlateDecode|^%PDF", re.M)  # a PDF read as text
TOKEN = re.compile(r"[A-Za-z]+(?:['’][A-Za-z]+)?")

# What to notice, written AFTER running.
DICTIONARY_NOTES = """\
  * LM was built for 10-Ks, and it shows: 2,345 negative words but only 347
    positive ones, and the words press releases use to brag - RECORD,
    GROWTH, EXCEEDED - are in no list. HEADWINDS is not negative either.
  * What LM gets right for us: LIABILITY, TAX, COST are NOT negative (a
    general-purpose dictionary would count them in every release)."""
CLEAN_NOTES = """\
  * Cleaning keeps ~40% of the words (median ~840 of 2,260). 1.5% of releases
    are left with < 100 words and get no score - mostly slide decks whose two
    columns were read as one (PSEG: legal page interleaved with the slides)
    and 2 PDFs saved as text. No score is better than a wrong one.
  * The legal drift is gone: on all text, negative words per 100 stay ~0.85
    from 2021 to 2026 while the legal share grows; on the narrative they
    FALL, 0.67 (2020, COVID) -> 0.37 (2026). Releases sound more upbeat every
    year; ranking within each month (12.2b) removes that common trend.
  * The rules came from looking at failures, in this order: the first run's
    extremes were risk lists after a forward-looking paragraph with no
    heading (Darden, Monarch Casino); then wrapped lines inside a safe harbor
    looked like headings and switched it back on (Interface). Now a legal
    line closes its section, and a forward-looking statement past the first
    fifth of the text ends the narrative. Apple: headline and the two CEO /
    CFO quotes kept; call details, About, contacts, table captions dropped."""
SCORE_NOTES = """\
  * LOSS and LOSSES are 32% of all negative hits, GAIN(S) 6% of positive:
    line-item names ('net loss per share', 'credit losses'). They are left
    out. Without them the score leans slightly toward loss-makers (rank corr
    with 'profitable' -0.11): biotechs and young tech firms write upbeat
    stories about 'progress' and 'opportunities'. The LEVEL mixes in what
    kind of company it is - one more reason to use the change (STEP 4).
  * Negation barely matters here: 0.4% of positive words follow 'not' etc.
  * Typical tone +0.67 (pos - neg per 100 words); 5%..95%: -0.68 .. +2.64.
    2020 is the low (+0.38). Banks and REITs are the flattest writers (+0.10
    to +0.33), technology the most upbeat (+1.12).
  * The extremes now read as real news: Under Armour, Krispy Kreme (its 2024
    cyber 'incident', 21 times), YETI (2023 recall). The top five positive
    are mostly T-Mobile - every quarter. That is house style, not news."""
CHANGE_NOTES = """\
  * Tone is sticky: rank correlation +0.69 with the same company's previous
    release, and about half of all variation (51%) is between companies.
    T-Mobile always brags, regional banks never do.
  * So the signal is the change. The change vs the previous release is less
    spread out (0.81) than the level (1.04); the change vs a year ago is
    wider (0.98) and available for fewer releases (77% vs 92%)."""
NUMBERS_NOTES = """\
  * My prediction was wrong: I expected tone change to correlate 0.2-0.3 with
    SUE. It is +0.06. SUE + revenue surprise explain 0.6% of the change in
    tone (median quarter). The words are nearly independent of the numbers.
  * The market does read them: change in tone vs the day -1..+1 return +0.082
    (80,000 releases), +0.062 after removing what SUE and revenue surprise
    explain. SUE itself is +0.24, so the words are the smaller part of the
    news - but not part of SUE's.
  * Open for 12.2b: is that +0.06 all priced in by day +1 (as P11's rating
    news was), or does some drift remain over the next months?"""


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def word_lists() -> dict[str, set[str]]:
    """The LM lists. A list column holds the year a word was added; a
    negative year means it was taken out again (e.g. BENEFIT, -2020)."""
    d = pd.read_csv(DICTIONARY, keep_default_na=False, usecols=["Word"] + LISTS)
    return {c: set(d.loc[d[c] > 0, "Word"].astype(str).str.upper()) for c in LISTS}


_LISTS: dict[str, set[str]] = {}


def _load_lists() -> None:
    _LISTS.update(word_lists())


# ===========================================================================
# Cleaning and scoring one release (run in worker processes)
# ===========================================================================
def is_heading(line: str) -> bool:
    n = len(line.split())
    return (n <= 12 and not line.rstrip().endswith((".", ":", ","))) or (n <= 15 and bool(SECTION.search(line)))


def narrative(lines: list[str]) -> list[str]:
    """Lines of management's own words. Headings above the first real
    paragraph are the headline and sub-headlines ('June quarter records
    for total company revenue and EPS'): kept, and they never switch a
    section off ('... CONFERENCE CALL SCHEDULED FOR ...')."""
    keep, started, out = True, False, []
    total, seen = sum(len(x.split()) for x in lines), 0
    for line in lines:
        seen += len(line.split())
        # A legal line with no heading above it opens a legal section too: the
        # risk list after it ('failure', 'inability', 'litigation' - Darden,
        # Monarch Casino) is the lawyers', until the next heading. It also ends
        # the title (a slide deck can open with its legal page - PSEG).
        if LEGAL.search(line):
            keep, started = False, True
            # Past the first fifth, the forward-looking statement runs to the
            # end: its wrapped short lines look like headings and would switch
            # it back on (Interface).
            if FORWARD.search(line) and seen > 0.2 * total:
                break
            continue
        if ADMIN.search(line):
            continue
        if is_heading(line):
            if started:
                keep = not SECTION.search(line)
            elif not SECTION.search(line):
                out.append(line)
            continue
        started = started or len(line.split()) >= 30
        if keep:
            out.append(line)
    return out


def tokens(text: str) -> list[str]:
    out = []
    for t in TOKEN.findall(text):
        t = t.upper().replace("’", "'")
        out.append(t[:-2] if t.endswith("'S") else t)
    return out


def count(words: list[str]) -> tuple[Counter, int]:
    """Hits per list ('Positive' only when not negated) and negated positives;
    also the individual positive/negative words, for STEP 3."""
    hits, negated = Counter(), 0
    for i, w in enumerate(words):
        if w in ACCOUNTING:
            hits["accounting"] += 1
            hits[("Positive" if w.startswith("GAIN") else "Negative", w)] += 1
            continue
        for name in LISTS:
            if w in _LISTS[name]:
                if name == "Positive" and any(v in NEGATORS or v.endswith("N'T")
                                              for v in words[max(0, i - WINDOW):i]):
                    negated += 1
                    continue
                hits[name] += 1
                if name in ("Positive", "Negative"):
                    hits[(name, w)] += 1
    return hits, negated


def score(job: tuple[str, str]) -> tuple[dict, Counter]:
    cik, acc = job
    body = gzip.decompress((TEXTS / cik / f"{acc}.txt.gz").read_bytes()).decode()
    text = [] if GARBAGE.search(body[:20_000]) else body.split("\n")[1:]
    lines = [t for t in text if not FILE_NAME.search(t)]
    every, kept = tokens(" ".join(lines)), tokens(" ".join(narrative(lines)))
    raw, _ = count(every)
    hits, negated = count(kept)
    row = {"words_all": len(every), "words": len(kept), "negated": negated, "garbage": not text,
           "neg_raw": raw["Negative"], "pos_raw": raw["Positive"], "acct": hits["accounting"],
           "loss": hits[("Negative", "LOSS")] + hits[("Negative", "LOSSES")]}
    row.update({name.lower()[:3]: hits[name] for name in LISTS})
    words = Counter({k: v for k, v in hits.items() if isinstance(k, tuple)})
    return row, words


# ===========================================================================
# STEP 1 - THE DICTIONARY
# ===========================================================================
def dictionary() -> None:
    banner("STEP 1 - THE DICTIONARY: WHICH WORDS COUNT AS NEGATIVE, POSITIVE, UNCERTAIN")
    lists = word_lists()
    print(f"Loughran-McDonald master dictionary 1993-2025 (built from 10-K filings):\n")
    for name, words in lists.items():
        print(f"  {name:<12} {len(words):>5,} words, e.g. " + ", ".join(sorted(words)[::max(1, len(words) // 6)][:6]))
    probe = ["STRONG", "IMPROVED", "ACHIEVED", "GAINS", "RECORD", "GROWTH", "EXCEEDED", "LOSS", "DECLINE",
             "IMPAIRMENT", "CHALLENGING", "HEADWINDS", "RESTRUCTURING", "UNCERTAIN", "VOLATILITY",
             "LIABILITY", "TAX", "COST", "BENEFIT"]
    print("\nCommon earnings-release words - in which list?\n")
    for w in probe:
        where = [name for name, words in lists.items() if w in words]
        print(f"  {w:<14} {', '.join(where) or '-'}")
    if DICTIONARY_NOTES:
        print(f"\nWhat to notice:\n{DICTIONARY_NOTES}")


# ===========================================================================
# STEP 2 - CLEANING
# ===========================================================================
def cleaning(t: pd.DataFrame) -> None:
    banner("STEP 2 - CLEANING: KEEP MANAGEMENT'S OWN WORDS, DROP THE LEGAL SECTIONS")
    q = t[["words_all", "words"]].quantile([0.05, 0.25, 0.5, 0.75, 0.95]).T
    q.index = ["all words", "narrative words"]
    print("Words per release, before and after cleaning:\n")
    print(q.to_string(float_format=lambda v: f"{v:,.0f}"))
    print(f"\nShare of words kept (median): {(t['words'] / t['words_all']).median():.0%}; "
          f"releases with < {MIN_WORDS} narrative words (no score): {(t['words'] < MIN_WORDS).mean():.1%}"
          f"\n(of which a PDF file saved as text: {t['garbage'].sum()})")
    by = t.groupby(t["filed"].dt.year).apply(lambda g: pd.Series({
        "legal share (12.1)": g["legal_share"].median(),
        "neg % all text": (g["neg_raw"] / g["words_all"]).median(),
        "neg % narrative": (g["neg"] / g["words"].where(g["words"] > 0)).median(),
    }), include_groups=False)
    print("\nNegative words per 100 words, by year (medians) - does cleaning remove the drift?\n")
    print(by.to_string(formatters={"legal share (12.1)": "{:.0%}".format,
                                   "neg % all text": lambda v: f"{100 * v:.2f}",
                                   "neg % narrative": lambda v: f"{100 * v:.2f}"}))

    # One example, line by line: Apple's latest release.
    a = t[t["ticker"] == "AAPL"].sort_values("filed").iloc[-1]
    text = gzip.decompress((TEXTS / a["cik"] / f"{a['accession']}.txt.gz").read_bytes()).decode().split("\n")[1:]
    lines = [x for x in text if not FILE_NAME.search(x)]
    keep = set(narrative(lines))
    print(f"\nApple, filed {a['filed']:%Y-%m-%d}: + kept, - dropped (first 90 characters of each line)\n")
    for x in lines:
        mark = "+" if x in keep else "-"
        print(f"  {mark} {x[:90]}")
    if CLEAN_NOTES:
        print(f"\nWhat to notice:\n{CLEAN_NOTES}")


# ===========================================================================
# STEP 3 - THE SCORE
# ===========================================================================
def scoring(t: pd.DataFrame, words: Counter) -> None:
    banner("STEP 3 - THE SCORE: NET TONE OF EACH RELEASE; WHICH WORDS DRIVE IT")
    s = t[t["tone"].notna()]
    print(f"Scored releases: {len(s):,} of {len(t):,}\n")
    q = s[["tone", "neg_pct", "pos_pct", "unc_pct"]].quantile([0.05, 0.25, 0.5, 0.75, 0.95]).T
    q.index = ["tone (pos - neg per 100 words)", "negative per 100 words", "positive per 100 words",
               "uncertain per 100 words"]
    print(q.to_string(float_format=lambda v: f"{v:,.2f}"))
    print(f"\nPositive words NOT counted because a negator came before them: "
          f"{s['negated'].sum() / (s['pos'].sum() + s['negated'].sum()):.1%} of all positive words")

    for name in ("Positive", "Negative"):
        c = Counter({w: n for (k, w), n in words.items() if k == name})
        total = sum(c.values())
        top = c.most_common(15)
        print(f"\nThe 15 most common {name.lower()} words ({sum(n for _, n in top) / total:.0%} of all "
              f"{name.lower()} hits; * = accounting label, left out):\n  "
              + ", ".join(f"{w}{'*' if w in ACCOUNTING else ''} {n / total:.1%}" for w, n in top))

    # Why the accounting labels are left out: they track profit and loss.
    p = s[s["profitable"].notna()]
    print("\nMedian score, profitable vs loss-making companies (P6's TTM 'profitable'):\n")
    by = p.groupby("profitable")[["tone_with_acct", "tone"]].median()
    by.index = ["loss-making" if v == 0 else "profitable" for v in by.index]
    by.columns = ["with LOSS/GAIN", "without (used)"]
    print(by.to_string(float_format=lambda v: f"{v:+.2f}"))
    for c, label in (("tone_with_acct", "with LOSS/GAIN"), ("tone", "without (used)")):
        print(f"  rank correlation with 'profitable', {label}: "
              f"{p[c].corr(p['profitable'].astype(float), method='spearman'):+.2f}")

    print("\nMedian tone by year:\n")
    print(s.groupby(s["filed"].dt.year)["tone"].median().to_string(float_format=lambda v: f"{v:+.2f}"))
    print("\nMedian tone by sector:\n")
    by = s.groupby("sector")["tone"].agg(["median", "size"]).sort_values("median")
    print(by.to_string(formatters={"median": "{:+.2f}".format, "size": "{:,}".format}))

    big = s[s["words"] >= 500].sort_values("tone")
    for label, rows in (("most negative", big.head(5)), ("most positive", big.tail(5).iloc[::-1])):
        print(f"\nThe 5 {label} releases (500+ narrative words):\n")
        for _, r in rows.iterrows():
            print(f"  {r['ticker']:<6} {r['filed']:%Y-%m-%d} tone {r['tone']:+.2f}  {r['title'][:80]}")
    if SCORE_NOTES:
        print(f"\nWhat to notice:\n{SCORE_NOTES}")


# ===========================================================================
# STEP 4 - LEVEL OR CHANGE?
# ===========================================================================
def changes(t: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 4 - LEVEL OR CHANGE? HOW MUCH OF TONE IS THE COMPANY'S FIXED STYLE")
    t = t.sort_values(["cik", "filed"]).copy()
    prev = t.groupby("cik")[["filed", "tone"]].shift()
    gap = (t["filed"] - prev["filed"]).dt.days
    t["tone_prev"] = prev["tone"].where(gap.between(*PREVIOUS))
    t["d_tone"] = t["tone"] - t["tone_prev"]
    # Same quarter last year: the release nearest 365 days before.
    back = t[["cik", "filed", "tone"]].dropna().rename(columns={"filed": "filed_ago", "tone": "tone_ago"})
    t["target"] = t["filed"] - pd.Timedelta(days=365)
    m = pd.merge_asof(t.sort_values("target"), back.sort_values("filed_ago"), left_on="target",
                      right_on="filed_ago", by="cik", direction="nearest",
                      tolerance=pd.Timedelta(days=(YEAR_AGO[1] - YEAR_AGO[0]) // 2))
    m["d_tone_yoy"] = m["tone"] - m["tone_ago"]
    t = m.drop(columns=["target", "filed_ago", "tone_ago"]).sort_values(["cik", "filed"])

    s = t[t["tone"].notna()]
    firm = s.groupby("cik")["tone"].transform("mean")
    n = s.groupby("cik")["tone"].transform("size")
    share = (firm[n >= 8].var() / s.loc[n >= 8, "tone"].var())
    pair = t[t["d_tone"].notna()]
    print(f"Tone vs the same company's previous release: rank correlation "
          f"{pair['tone'].corr(pair['tone_prev'], method='spearman'):+.2f} ({len(pair):,} pairs)")
    print(f"Share of tone's variance that is BETWEEN companies (companies with 8+ releases): {share:.0%}")
    print(f"\nSpread (standard deviation): tone {s['tone'].std():.2f}, change vs previous "
          f"{t['d_tone'].std():.2f}, change vs a year ago {t['d_tone_yoy'].std():.2f}")
    print(f"Releases with a change vs previous: {t['d_tone'].notna().mean():.0%}; "
          f"vs a year ago: {t['d_tone_yoy'].notna().mean():.0%}")
    # The examples the plan named: industries that always sound negative.
    by = (s.groupby("industry")["tone"].agg(["median", "size"]).query("size >= 300").sort_values("median"))
    print("\nThe 5 most negative and 5 most positive industries by median tone (300+ releases):\n")
    print(pd.concat([by.head(5), by.tail(5)]).to_string(
        formatters={"median": "{:+.2f}".format, "size": "{:,}".format}))
    if CHANGE_NOTES:
        print(f"\nWhat to notice:\n{CHANGE_NOTES}")
    return t


# ===========================================================================
# STEP 5 - IS TONE JUST THE NUMBERS AGAIN?
# ===========================================================================
def numbers(t: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 5 - IS TONE JUST THE NUMBERS AGAIN? TONE VS SUE, REVENUE SURPRISE, EAR")
    a = pd.read_parquet(SIGNALS, columns=["symbol", "date", "SUE", "revenue", "EAR"]).rename(
        columns={"symbol": "ticker", "date": "announced", "revenue": "rev_surprise"})
    t = t.merge(a.drop_duplicates(["ticker", "announced"]), on=["ticker", "announced"], how="left")
    cols = ["tone", "d_tone", "d_tone_yoy", "SUE", "rev_surprise", "EAR"]
    print(f"Releases with P10's SUE: {t['SUE'].notna().mean():.0%}, revenue surprise: "
          f"{t['rev_surprise'].notna().mean():.0%}, EAR: {t['EAR'].notna().mean():.0%}\n")
    print("Rank correlations (each pair on the releases that have both):\n")
    print(t[cols].corr(method="spearman").round(2).to_string())

    # Tone left over after the numbers: within each calendar quarter, regress the
    # rank of the change on the ranks of SUE and revenue surprise (missing -> 0.5).
    t["quarter"] = t["filed"].dt.to_period("Q")
    rank = lambda c: t.groupby("quarter")[c].rank(pct=True)
    x = pd.DataFrame({"y": rank("d_tone"), "sue": rank("SUE"), "rev": rank("rev_surprise").fillna(0.5),
                      "quarter": t["quarter"]})
    x = x[x["y"].notna() & x["sue"].notna()]
    r2, resid = [], []
    for _, g in x.groupby("quarter"):
        X = np.column_stack([np.ones(len(g)), g["sue"], g["rev"]])
        beta, *_ = np.linalg.lstsq(X, g["y"].to_numpy(), rcond=None)
        e = g["y"].to_numpy() - X @ beta
        r2.append(1 - e.var() / g["y"].var(ddof=0))
        resid.append(pd.Series(e, index=g.index))
    t["d_tone_resid"] = pd.concat(resid)
    print(f"\nChange in tone explained by SUE + revenue surprise (R-squared per quarter): "
          f"median {np.median(r2):.1%}, range {min(r2):.1%} .. {max(r2):.1%}")
    e = t[t["EAR"].notna()]
    print("\nDoes the market react to the words? Rank correlation with EAR (days -1..+1):\n")
    for c, label in (("d_tone", "change in tone"), ("d_tone_resid", "change in tone beyond the numbers"),
                     ("SUE", "SUE (for comparison)")):
        ok = e[[c, "EAR"]].dropna()
        print(f"  {label:<36} {ok[c].corr(ok['EAR'], method='spearman'):+.3f}  ({len(ok):,} releases)")
    if NUMBERS_NOTES:
        print(f"\nWhat to notice:\n{NUMBERS_NOTES}")
    return t.drop(columns=["quarter"])


def load() -> pd.DataFrame:
    r = pd.read_parquet(OUT / "releases_checked.parquet")
    # 12.1's own 'words' counted whitespace pieces; this file counts tokens.
    r = r[r["main"] & (r["text_chars"] > 0)].drop(columns=["words"]).reset_index(drop=True)
    with ProcessPoolExecutor(8, initializer=_load_lists) as pool:
        got = list(pool.map(score, zip(r["cik"], r["accession"]), chunksize=200))
    words = sum((w for _, w in got), Counter())
    t = pd.concat([r, pd.DataFrame([row for row, _ in got])], axis=1)
    ok = t["words"] >= MIN_WORDS
    for c in ("neg", "pos", "unc"):
        t[f"{c}_pct"] = (100 * t[c] / t["words"]).where(ok)
    t["tone"] = t["pos_pct"] - t["neg_pct"]
    gain = t["acct"] - t["loss"]
    t["tone_with_acct"] = (100 * (t["pos"] + gain - t["neg"] - t["loss"]) / t["words"]).where(ok)
    t["title"] = [first_line(c, a) for c, a in zip(t["cik"], t["accession"])]
    p = (pd.read_parquet(PANEL, columns=["cik", "month", "sector", "industry", "profitable"])
         .drop_duplicates(["cik", "month"]))
    t["month"] = t["filed"].dt.to_period("M")
    t = t.merge(p, on=["cik", "month"], how="left").drop(columns=["month"])
    return t, words


def first_line(cik: str, acc: str) -> str:
    text = gzip.decompress((TEXTS / cik / f"{acc}.txt.gz").read_bytes()).decode().split("\n")[1:]
    return next((x for x in text if not FILE_NAME.search(x)), "")


def main() -> None:
    dictionary()
    t, words = load()
    cleaning(t)
    scoring(t, words)
    t = changes(t)
    t = numbers(t)
    keep = ["cik", "ticker", "accession", "filed", "accepted", "announced", "sector", "industry", "words_all",
            "words", "neg", "pos", "unc", "lit", "negated", "neg_raw", "pos_raw", "tone", "neg_pct", "pos_pct", "unc_pct",
            "tone_with_acct", "acct", "loss", "profitable", "tone_prev", "d_tone", "d_tone_yoy",
            "d_tone_resid", "SUE", "rev_surprise", "EAR"]
    t[keep].to_parquet(OUT / "tone.parquet")


if __name__ == "__main__":
    main()
