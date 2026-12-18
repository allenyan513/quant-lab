"""Berkshire Hathaway's 13F filings at the SEC: read one filing, and put a quarter's holdings together.

A 13F lists what a fund held at the end of a quarter (CUSIP, shares, market value). It is filed up to 45 days later, and
Berkshire often asks the SEC to keep a new position secret for a while: that position comes out months later in an
amendment (13F-HR/A, "adds new holdings entries"). So every row keeps the day it became public (`known_date`), and a
quarter is the original filing plus its later amendments.

Two formats: a plain-text table until mid-2013, then an XML information table. Both carry the filing's own total value
and row count, which `parse` checks the rows against. Values are in thousands of dollars until the end of 2022, in
dollars after (an SEC rule, filings from 2023-01-03); `value_usd` is always dollars.
"""
from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime

import pandas as pd

DOLLARS_FROM = date(2023, 1, 3)           # filings from this day report values in dollars, not thousands
FORMS = ("13F-HR", "13F-HR/A")            # 13FCONP (the confidential request itself) has no public rows
ROW_COLUMNS = ["cusip", "issuer", "title_of_class", "value", "shares", "sh_prn", "put_call"]

# A CUSIP in the text tables, often written "025816 10 9": 6 + 2 + 1 characters, with at least three digits.
_CUSIP = re.compile(r"(?<![\w,.$])([0-9A-Z]{6,7}) ?([0-9A-Z]{2}) ?([0-9A-Z])(?![\w,])")
# CUSIPs mistyped in the filings themselves (checked against the issuer named on the same row).
TYPOS = {"949773V107": "94973V107"}      # WellPoint, 2008 Q1: one digit doubled
_NUM = re.compile(r"\d[\d,]*")
# A real row marks its investment discretion ("X" in a column, or the word); a wrapped "Other Managers" cell doesn't.
_DISCRETION = re.compile(r"\bX\b|Shared|Sole|Defined")
_HEADER_WORDS = re.compile(r"column|name of issuer|title of|cusip|principal|discretion|voting|thousands|-{4,}", re.I)


class ParseError(ValueError):
    pass


@dataclass
class Filing:
    form: str                  # 13F-HR or 13F-HR/A
    period: date               # the quarter end it reports
    filed: date                # the day it became public
    amendment: str | None      # None, "RESTATEMENT" or "NEW HOLDINGS"
    entry_total: int | None    # the row count and value total the filing states about itself
    value_total: int | None
    rows: pd.DataFrame = field(repr=False)


def _day(text: str) -> date:
    return datetime.strptime(text.strip(), "%Y%m%d").date()


def _int(text: str) -> int:
    return int(text.replace(",", "").replace("$", "").strip())


def _header(text: str, name: str) -> str:
    m = re.search(rf"^\s*{name}:\s*(\S+)", text, re.M)
    if not m:
        raise ParseError(f"no {name} in the filing header")
    return m.group(1)


def parse(text: str) -> Filing:
    """One complete submission (the accession's .txt file) → a Filing whose rows match the totals it states."""
    form = _header(text, "CONFORMED SUBMISSION TYPE")
    period, filed = _day(_header(text, "CONFORMED PERIOD OF REPORT")), _day(_header(text, "FILED AS OF DATE"))
    if "<informationTable" in text or ":informationTable" in text:
        amendment, entries, value, rows = _parse_xml(text)
    else:
        amendment, entries, value, rows = _parse_text(text)
    if form == "13F-HR":
        amendment = None
    f = Filing(form, period, filed, amendment, entries, value, rows)
    _check(f)
    return f


def _check(f: Filing) -> None:
    if f.entry_total is not None and f.entry_total != len(f.rows):
        raise ParseError(f"{f.form} {f.period}: read {len(f.rows)} rows, the filing says {f.entry_total}")
    if f.value_total is not None:
        got = int(f.rows["value"].sum())
        if abs(got - f.value_total) > max(5, 0.0005 * f.value_total):       # the filer's own rounding
            raise ParseError(f"{f.form} {f.period}: rows add up to {got:,}, the filing says {f.value_total:,}")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _xml_blocks(text: str) -> list[ET.Element]:
    out = []
    for block in re.findall(r"<XML>(.*?)</XML>", text, re.S):
        out.append(ET.fromstring(block.strip()))
    return out


def _find(el: ET.Element, name: str) -> str | None:
    for e in el.iter():
        if _local(e.tag) == name:
            return (e.text or "").strip()
    return None


def _parse_xml(text: str):
    amendment = entries = value = None
    rows = []
    for root in _xml_blocks(text):
        if _local(root.tag) == "informationTable":
            for it in root:
                if _local(it.tag) != "infoTable":
                    continue
                rows.append({"cusip": _find(it, "cusip").upper(), "issuer": _find(it, "nameOfIssuer"),
                             "title_of_class": _find(it, "titleOfClass"), "value": _int(_find(it, "value")),
                             "shares": _int(_find(it, "sshPrnamt")), "sh_prn": _find(it, "sshPrnamtType"),
                             "put_call": (_find(it, "putCall") or None)})
        else:                                   # the cover page (primary document)
            amendment = (_find(root, "amendmentType") or "").upper() or None
            if (n := _find(root, "tableEntryTotal")) is not None:
                entries = _int(n)
            if (v := _find(root, "tableValueTotal")) is not None:
                value = _int(v)
    return amendment, entries, value, pd.DataFrame(rows, columns=ROW_COLUMNS)


def _parse_text(text: str):
    amendment = None
    if re.search(r"\[\s*[xX]\s*\]\s*is a restatement", text):
        amendment = "RESTATEMENT"
    elif re.search(r"\[\s*[xX]\s*\]\s*adds new holdings", text):
        amendment = "NEW HOLDINGS"
    m = re.search(r"Entry Total:\s*\$?([\d,]+)", text)
    entries = _int(m.group(1)) if m else None
    m = re.search(r"Value Total:\s*\$?([\d,]+)", text)
    value = _int(m.group(1)) if m else None
    # The table starts after the header row that names the columns.
    start = re.search(r"Name of Issuer.*\n", text, re.I)
    body = text[start.end():] if start else text
    rows, name, current = [], [], None
    for line in body.splitlines():
        if re.match(r"\s*</?(S|C|TABLE|CAPTION|PAGE|DOCUMENT|TEXT)\b", line, re.I) or not line.strip():
            continue
        # the first CUSIP-shaped word with three digits ("DAVITA INC" has the shape too, but no digits)
        m = next((m for m in _CUSIP.finditer(line) if sum(ch.isdigit() for ch in "".join(m.groups())) >= 3), None)
        if m:
            nums = _NUM.findall(line[m.end():])
            if len(nums) < 2:
                continue
            pre = line[:m.start()].split()
            cls = pre.pop() if pre else ""
            rest = line[m.end():].upper()
            cusip = "".join(m.groups())
            current = {"cusip": TYPOS.get(cusip, cusip), "issuer": " ".join(name + pre).strip(), "title_of_class": cls,
                       "sh_prn": "PRN" if re.search(r"\bPRN\b", rest) else "SH",
                       "put_call": "PUT" if " PUT" in rest else "CALL" if " CALL" in rest else None}
            rows.append({**current, "value": _int(nums[0]), "shares": _int(nums[1])})
            name = []
        elif current and re.match(r"\s{10,}\d", line) and len(_NUM.findall(line)) >= 2 and _DISCRETION.search(line):
            nums = _NUM.findall(line)                       # the same stock, held by another Berkshire company
            rows.append({**current, "value": _int(nums[0]), "shares": _int(nums[1])})
        elif _HEADER_WORDS.search(line) or line.lstrip().startswith(("Total", "GRAND")):
            name = []
        elif not line.startswith(" " * 10):
            name.append(line.strip())                       # the issuer's name, wrapped over lines
    return amendment, entries, value, pd.DataFrame(rows, columns=ROW_COLUMNS)


def rows(f: Filing, accession: str) -> pd.DataFrame:
    """A filing's rows summed per CUSIP (one stock held by several Berkshire companies is one row), with value in
    dollars and the filing's dates."""
    r = f.rows.copy()
    r["put_call"] = r["put_call"].fillna("")
    scale = 1 if f.filed >= DOLLARS_FROM else 1000
    g = (r.groupby(["cusip", "put_call", "sh_prn"], as_index=False)
          .agg(issuer=("issuer", "first"), title_of_class=("title_of_class", "first"),
               shares=("shares", "sum"), value=("value", "sum")))
    g["value_usd"] = g.pop("value") * scale
    g["issuer"] = g["issuer"].map(lambda n: html.unescape(n) if isinstance(n, str) else n)
    g.insert(0, "date", pd.Timestamp(f.period))
    g.insert(1, "known_date", pd.Timestamp(f.filed))
    g["form"], g["amendment"], g["accession"] = f.form, f.amendment or "", accession
    return g


def quarters(filings: pd.DataFrame) -> pd.DataFrame:
    """Every quarter's holdings once all its filings are out: the original (or the latest restatement) plus the
    amendments that add new holdings. known_date is when the last piece of a position became public.

    filings: rows() of many filings stacked. Returns date, cusip, put_call, sh_prn, issuer, title_of_class, shares,
    value_usd, known_date, first_known (when the first piece became public)."""
    keys = ["date", "cusip", "put_call", "sh_prn"]
    parts = []
    for _, q in filings.groupby("date"):
        base = q[q["amendment"] != "NEW HOLDINGS"]
        if base.empty:
            continue
        # one filing only: the latest; two on the same day (an original and its restatement, 2009 Q4) → the later accession
        newest = base.sort_values(["known_date", "accession"])["accession"].iloc[-1]
        last = base[base["accession"] == newest]
        parts.append(pd.concat([last, q[(q["amendment"] == "NEW HOLDINGS") & (q["known_date"] >= last["known_date"].max())]]))
    if not parts:
        return pd.DataFrame(columns=keys + ["issuer", "title_of_class", "shares", "value_usd", "known_date", "first_known"])
    allq = pd.concat(parts)
    return (allq.groupby(keys, as_index=False)
                .agg(issuer=("issuer", "first"), title_of_class=("title_of_class", "first"), shares=("shares", "sum"),
                     value_usd=("value_usd", "sum"), known_date=("known_date", "max"), first_known=("known_date", "min")))
