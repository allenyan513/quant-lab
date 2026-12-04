"""News acquisition, historical symbol resolution, and timestamp provenance.

FMP documents publication dates, not historical feed observation times. An
archive fetched now is therefore known NOW, never backdated to publication.
This adapter is useful for audited ingestion/forward collection; it cannot by
itself supply a historical first-seen dataset. No production data is written.
"""
from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

from quantlab.core import NY

from .news_signal import normalize_news

FMP_NEWS = "news/stock"
FMP_DOCS = "https://site.financialmodelingprep.com/developer/docs/stable/search-stock-news"


def timestamp(value, source_timezone: str | None = None) -> pd.Timestamp:
    """Parse a provider time without silently assuming the timezone of a naive string."""
    stamp = pd.Timestamp(value)
    if pd.isna(stamp):
        raise ValueError("Missing timestamp")
    if stamp.tzinfo is None:
        if not source_timezone:
            raise ValueError("Provider timestamp lacks an offset; supply its verified source timezone")
        stamp = stamp.tz_localize(ZoneInfo(source_timezone), ambiguous="raise", nonexistent="raise")
    return stamp.tz_convert("UTC")


class SymbolHistory:
    """Resolve a provider ticker at publication time, with inclusive validity dates.

    Required columns: symbol, sid, start_date, end_date, known_date. The official
    symbols table can be exported through DataPortal (symbol_fmp -> symbol).
    Reject overlapping symbol assignments, including reused tickers with an
    ambiguous boundary. Never silently map all historical news to today's owner.
    """

    def __init__(self, frame: pd.DataFrame):
        required = {"symbol", "sid", "start_date", "end_date", "known_date"}
        if missing := required.difference(frame.columns):
            raise ValueError(f"Symbol history is missing columns: {sorted(missing)}")
        self.frame = frame[list(sorted(required))].copy()
        symbols = self.frame["symbol"]
        if symbols.isna().any() or symbols.astype(str).str.strip().eq("").any():
            raise ValueError("Symbol history contains an empty ticker")
        self.frame["symbol"] = symbols.astype(str).str.strip().str.upper()
        sid = pd.to_numeric(self.frame["sid"], errors="raise")
        if sid.isna().any() or not np.isfinite(sid).all() or (sid <= 0).any() or (sid % 1 != 0).any():
            raise ValueError("Symbol history requires positive integer sids")
        self.frame["sid"] = sid.astype("int64")
        for name in ("start_date", "end_date", "known_date"):
            self.frame[name] = pd.to_datetime(self.frame[name], errors="raise").dt.normalize()
        if self.frame[["start_date", "known_date"]].isna().any().any():
            raise ValueError("Every symbol assignment needs start_date and known_date")
        if (self.frame.end_date < self.frame.start_date).any():
            raise ValueError("Symbol end_date precedes start_date")
        self.frame = self.frame.drop_duplicates().sort_values(["symbol", "start_date"])
        for _, group in self.frame.groupby("symbol"):
            previous_end = None
            for row in group.itertuples():
                if previous_end is not None and row.start_date <= previous_end:
                    raise ValueError(f"Overlapping historical assignments for {row.symbol}")
                previous_end = row.end_date if pd.notna(row.end_date) else pd.Timestamp.max.normalize()
        self.by_symbol = dict(tuple(self.frame.groupby("symbol")))

    def resolve(self, symbol: str, at) -> int:
        day = timestamp(at).tz_convert(NY).tz_localize(None).normalize()
        group = self.by_symbol.get(symbol.strip().upper())
        if group is None:
            raise LookupError(f"Unknown historical symbol: {symbol}")
        rows = group[(group.start_date <= day) & (group.end_date.isna() | (group.end_date >= day))
                     & (group.known_date <= day)]
        if len(rows) != 1:
            raise LookupError(f"No unique historical assignment for {symbol} on {day.date()}")
        return int(rows.sid.iloc[0])


def _write_json(path: Path, data) -> None:
    """New archives only: never replace evidence from a previous acquisition."""
    with path.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, allow_nan=False)
        handle.write("\n")


def fetch_fmp(client, folder: Path, symbols: list[str], first: str, last: str, *,
              limit=250, max_pages=5, now: Callable = lambda: datetime.now(UTC)) -> dict:
    """Bounded acquisition via the existing rate/budget/retry-aware FmpClient.

    No credentials are recorded. Raw pages include the actual response-complete
    observation time. At the page cap, preserve partial evidence and FAIL rather
    than presenting a truncated sample as a complete historical download.
    Supply smaller date windows if pagination is exhausted. FMP's documented
    limits are 250 records/request and page numbers 0..100 (checked 2026-12-02).
    """
    if not 1 <= limit <= 250 or not 1 <= max_pages <= 101:
        raise ValueError("Use limit 1..250 and max_pages 1..101")
    first_day, last_day = pd.Timestamp(first), pd.Timestamp(last)
    if first_day.tzinfo or last_day.tzinfo or first_day != first_day.normalize() or last_day != last_day.normalize():
        raise ValueError("Fetch bounds must be timezone-naive calendar dates")
    if first_day > last_day:
        raise ValueError("last precedes first")
    symbols = list(dict.fromkeys(symbol.strip().upper() for symbol in symbols))
    if not symbols or any(not re.fullmatch(r"[A-Z0-9][A-Z0-9.\-]{0,19}", symbol) for symbol in symbols):
        raise ValueError("Supply explicit, nonempty provider tickers")
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=False)
    manifest = {"schema": 1, "provider": "fmp", "endpoint": FMP_NEWS, "docs": FMP_DOCS,
                "symbols": symbols, "first": str(first_day.date()), "last": str(last_day.date()),
                "pagination_complete": False, "pages": [], "records": 0,
                "availability_basis": "local_capture", "historical_first_seen_provided": False}
    seen = set()
    try:
        for page in range(max_pages):
            params = {"symbols": ",".join(symbols), "from": manifest["first"], "to": manifest["last"],
                      "page": page, "limit": limit}
            payload = client.get(FMP_NEWS, **params)
            observed = timestamp(now()).isoformat()
            if not isinstance(payload, list) or any(not isinstance(row, dict) for row in payload):
                raise ValueError("FMP stock-news response must be a list of objects")
            encoded = json.dumps(payload, sort_keys=True, allow_nan=False).encode()
            digest = hashlib.sha256(encoded).hexdigest()
            filename = f"page_{page:03d}.json"
            _write_json(folder / filename, {"schema": 1, "provider": "fmp", "request": params,
                                          "observed_at": observed, "records": payload})
            manifest["pages"].append({"file": filename, "records": len(payload), "payload_sha256": digest,
                                       "observed_at": observed})
            manifest["records"] += len(payload)
            if payload and digest in seen:
                raise ValueError("Provider repeated a page; pagination cannot be trusted")
            seen.add(digest)
            if not payload:
                manifest["pagination_complete"] = True
                break
        if not manifest["pagination_complete"]:
            raise ValueError("Page cap reached; archive is incomplete. Retry a smaller date range in a new directory.")
    finally:
        _write_json(folder / "manifest.json", manifest)
    return manifest


def prepare_fmp(folder: Path, history: SymbolHistory, source_timezone: str | None = None) -> tuple[pd.DataFrame, dict]:
    """Convert verified captures; never replace local observation with publication time.

    Symbol resolution uses publication time. Archive revisions are treated as
    snapshots first knowable at capture. Unresolved/malformed rows are counted
    and returned in an audit, not silently remapped or declared valid history.
    """
    folder = Path(folder)
    manifest = json.loads((folder / "manifest.json").read_text())
    if manifest.get("provider") != "fmp" or manifest.get("schema") != 1 or not manifest.get("pagination_complete"):
        raise ValueError("Expected a complete FMP capture manifest (schema 1)")
    rows, rejected = [], []
    for item in manifest["pages"]:
        name = item["file"]
        if not re.fullmatch(r"page_\d{3}\.json", name):
            raise ValueError("Invalid page name in manifest")
        capture = json.loads((folder / name).read_text())
        records = capture["records"]
        digest = hashlib.sha256(json.dumps(records, sort_keys=True, allow_nan=False).encode()).hexdigest()
        if digest != item["payload_sha256"] or capture.get("observed_at") != item["observed_at"]:
            raise ValueError(f"Capture does not match manifest: {name}")
        observed = timestamp(capture["observed_at"])
        for index, raw in enumerate(records):
            try:
                published = timestamp(raw.get("publishedDate"), source_timezone)
                if published > observed:
                    raise ValueError("Publication is after capture; inspect source timezone/clock")
                symbol = raw.get("symbol")
                if not isinstance(symbol, str) or not symbol.strip():
                    raise ValueError("Missing provider symbol")
                sid = history.resolve(symbol, published)
                headline = raw.get("title")
                source = raw.get("publisher") or raw.get("site")
                if not isinstance(headline, str) or not headline.strip() or not isinstance(source, str) or not source.strip():
                    raise ValueError("Missing title/publisher")
                rows.append({"sid": sid, "headline": headline, "source": source, "url": raw.get("url"),
                             "published_at": published, "first_seen_at": observed, "fetched_at": observed,
                             "provider": "fmp", "availability_basis": "local_capture"})
            except (ValueError, TypeError, KeyError, LookupError) as error:
                rejected.append({"page": name, "row": index, "reason": str(error)})
    columns = ["sid", "headline", "source", "url", "published_at", "first_seen_at", "fetched_at", "provider", "availability_basis"]
    normalized = normalize_news(pd.DataFrame(rows, columns=columns))
    audit = {"provider": "fmp", "source_timezone": source_timezone, "input_records": manifest["records"],
             "accepted_before_deduplication": len(rows), "accepted_after_deduplication": len(normalized),
             "rejected_records": len(rejected), "rejections": rejected,
             "historical_first_seen_provided": False, "availability_basis": "local_capture",
             "warning": "Historical publication dates do not establish historical availability; audit the actual split coverage."}
    return normalized, audit
