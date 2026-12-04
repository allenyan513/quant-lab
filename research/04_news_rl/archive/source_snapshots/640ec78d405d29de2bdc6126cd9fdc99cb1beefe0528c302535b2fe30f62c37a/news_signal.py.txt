"""Point-in-time company news and executable-open labels for short-horizon research.

This is an offline research adapter, not a production feature or trading strategy.
Market inputs come from dated DataPortal reads. Only add_targets reads future prices.
"""
from __future__ import annotations

import hashlib
import re
from collections.abc import Sequence

import numpy as np
import pandas as pd

from quantlab.core import NY

MARKET_FEATURES = ("ret_1d", "ret_5d", "vol_20d", "rsi_14", "log_cap")
TEXT_BUCKETS = 32
EVENT_WORDS = {
    "leadership": {"ceo", "resigns", "resignation", "successor", "retires"},
    "earnings": {"earnings", "guidance", "revenue", "profit"},
    "legal": {"lawsuit", "investigation", "fraud", "settlement"},
    "product": {"launch", "launches", "approval", "recall"},
}
NEWS_FEATURES = ("news_count", *[f"news_{key}" for key in EVENT_WORDS],
                 *[f"news_text_{i}" for i in range(TEXT_BUCKETS)])


def _utc(values: pd.Series, name: str) -> pd.Series:
    """Require explicit timezone information; never guess a provider's timezone."""
    if isinstance(values.dtype, pd.DatetimeTZDtype):
        if values.isna().any():
            raise ValueError(f"{name} must not contain missing timestamps")
        return values.dt.tz_convert("UTC")
    stamps = []
    for value in values:
        stamp = pd.Timestamp(value)
        if pd.isna(stamp) or stamp.tzinfo is None:
            raise ValueError(f"{name} requires nonempty timezone-aware timestamps (ISO 8601 with Z or offset)")
        stamps.append(stamp.tz_convert("UTC"))
    return pd.Series(pd.to_datetime(stamps, utc=True), index=values.index)


def normalize_news(raw: pd.DataFrame) -> pd.DataFrame:
    """Validate news and deduplicate normalized headlines per sid/publication day.

    Required: sid, headline, source, published_at, first_seen_at. first_seen_at is
    a documented historical feed observation or the actual local capture time.
    A local capture today must never be backdated for a historical backtest.
    Availability is max(publication, observation). known_date uses its Eastern
    calendar date: DataPortal conservatively delays non-session news until that
    date has passed a trading-session close. Original timestamps are retained.
    No pretrained text model or manually assigned sentiment is used here.
    """
    required = {"sid", "headline", "source", "published_at", "first_seen_at"}
    if missing := required.difference(raw.columns):
        raise ValueError(f"News is missing columns: {sorted(missing)}")
    provenance = ("url", "provider", "article_id", "availability_basis", "fetched_at")
    out = raw[list(sorted(required)) + [name for name in provenance if name in raw]].copy().reset_index(drop=True)
    sid = pd.to_numeric(out["sid"], errors="raise")
    if sid.isna().any() or (~np.isfinite(sid)).any() or (sid <= 0).any() or (sid % 1 != 0).any():
        raise ValueError("sid must be a positive integer security identifier, not a ticker")
    out["sid"] = sid.astype("int64")
    for col in ("headline", "source"):
        if out[col].isna().any() or out[col].astype(str).str.strip().eq("").any():
            raise ValueError(f"{col} must not be empty")
        out[col] = out[col].astype(str).str.strip()
    for col in ("published_at", "first_seen_at"):
        out[col] = _utc(out[col], col)
    out["available_at"] = out[["published_at", "first_seen_at"]].max(axis=1)
    out["known_date"] = out["available_at"].dt.tz_convert(NY).dt.tz_localize(None).dt.normalize()
    out["date"] = out["known_date"]
    normalized = out["headline"].str.lower().str.replace(r"[^\w]+", " ", regex=True).str.strip()
    out["_headline_key"] = normalized
    out["_publication_day"] = out["published_at"].dt.tz_convert(NY).dt.date
    out = out.sort_values(["available_at", "sid", "source", "headline"], kind="stable")
    out = out.drop_duplicates(["sid", "_headline_key", "_publication_day"], keep="first")
    out = out.drop(columns=["_headline_key", "_publication_day"])
    return out.reset_index(drop=True)


def news_features(news: pd.DataFrame, day, sids: Sequence[int], lookback_days: int = 3) -> pd.DataFrame:
    """Aggregate visible news in a trailing calendar window at 09:00 Eastern.

    Caller passes DataPortal.at(day).mine(...), so its conservative date gate is
    also respected. The additional exact-time gate is defense in depth. Hashed
    words and event-keyword counts are a transparent baseline, not causal claims.
    """
    if lookback_days < 1:
        raise ValueError("lookback_days must be positive")
    result = pd.DataFrame(0.0, index=pd.Index(sids, name="sid"), columns=NEWS_FEATURES)
    if news.empty:
        return result
    decision = pd.Timestamp(day).normalize().tz_localize(NY) + pd.Timedelta(hours=9)
    available = _utc(news["available_at"], "available_at")
    eligible = news[(available < decision) & (available >= decision - pd.Timedelta(days=lookback_days))]
    for sid, articles in eligible.groupby("sid"):
        if sid not in result.index:
            continue
        vector = np.zeros(len(NEWS_FEATURES))
        vector[0] = np.log1p(len(articles))
        for headline in articles["headline"]:
            words = re.findall(r"[a-z]+", headline.lower())
            unique = set(words)
            for i, vocabulary in enumerate(EVENT_WORDS.values(), start=1):
                vector[i] += bool(unique & vocabulary)
            for word in words:
                bucket = int.from_bytes(hashlib.blake2b(word.encode(), digest_size=4).digest(), "big") % TEXT_BUCKETS
                vector[1 + len(EVENT_WORDS) + bucket] += 1 / max(1, len(words))
        vector[1:] /= len(articles)
        result.loc[sid] = vector
    return result


def add_targets(panel: pd.DataFrame, opens: pd.DataFrame, horizons=(1, 3, 5)) -> pd.DataFrame:
    """Research-only labels: adjusted open[t+h] / open[t] - 1.

    opens must be indexed by ALL exchange sessions, not only a stock's observed
    bars. Missing entries/exits remain missing; never forward-fill halts or
    delistings. Adjacent opens give a 1-session holding period. No clipping.
    """
    if not opens.index.is_monotonic_increasing or not opens.index.is_unique or not opens.columns.is_unique:
        raise ValueError("Open prices need unique columns and unique, ascending exchange sessions")
    if any(not isinstance(h, int) or isinstance(h, bool) or h < 1 for h in horizons):
        raise ValueError("Horizons must be positive integers")
    out = panel.copy()
    days = pd.DatetimeIndex(opens.index)
    if days.tz is not None:
        raise ValueError("Session dates must be timezone-naive")
    row_days = pd.to_datetime(out["date"])
    positions = days.get_indexer(row_days)
    columns = opens.columns.get_indexer(out["sid"])
    values = opens.to_numpy(dtype=float)
    for h in horizons:
        returns = np.full(len(out), np.nan)
        exits = np.full(len(out), np.datetime64("NaT"), dtype="datetime64[ns]")
        valid = (positions >= 0) & (positions + h < len(days)) & (columns >= 0)
        rows = np.flatnonzero(valid)
        entry = values[positions[rows], columns[rows]]
        exit_ = values[positions[rows] + h, columns[rows]]
        usable = np.isfinite(entry) & np.isfinite(exit_) & (entry > 0) & (exit_ > 0)
        rows = rows[usable]
        returns[rows] = exit_[usable] / entry[usable] - 1
        exits[rows] = days.to_numpy()[positions[rows] + h]
        out[f"return_{h}d"] = returns
        out[f"exit_{h}d"] = exits
    return out


def build_panel(portal, news_table: str, first, last, horizons=(1, 3, 5), lookback_days=3) -> pd.DataFrame:
    """Use official daily features, dated news reads, and future prices only for labels.

    No new production tables or feature definitions. Uses the point-in-time
    universe, including stocks no longer listed today. last caps label prices too.
    """
    first, last = pd.Timestamp(first).date(), pd.Timestamp(last).date()
    if last < first:
        raise ValueError("last must not precede first")
    days = portal.sessions(first=first, last=last)
    frames = []
    for day in days:
        dated = portal.at(day)
        market = dated.features(names=MARKET_FEATURES, on=day, grid="D")
        if market.empty:
            continue
        visible = dated.mine(news_table)
        news = news_features(visible, day, market.index, lookback_days)
        frame = market[list(MARKET_FEATURES)].join(news)
        frame["date"] = pd.Timestamp(day)
        frames.append(frame.reset_index())
    if not frames:
        raise ValueError("No official daily feature rows in this range. Pull data and check daily-grid coverage.")
    panel = pd.concat(frames, ignore_index=True).sort_values(["date", "sid"]).reset_index(drop=True)
    opens = portal.price_matrix("open", first=first, last=last, adjust="total")
    opens = opens.reindex(pd.DatetimeIndex(days))
    return add_targets(panel, opens, horizons)
