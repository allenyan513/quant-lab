"""Exploratory public-data baseline using StockNet's social posts and prices.

python -m quantlab.research.public_stocknet fetch --output data/mine/public_stocknet_v1
python -m quantlab.research.public_stocknet run --data data/mine/public_stocknet_v1 --output data/runs/stocknet_dev_001

This is separate from the strict provider-first-seen study. StockNet has post
creation times, not historical arrival times: availability is ASSUMED to be
creation + 24 hours, then conservatively gated by completed exchange sessions.
No first_seen_at timestamp is invented. This older development experiment cannot
evaluate the intended December 2025–November 2026 final holdout.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote
from urllib.request import Request, urlopen

import pandas as pd

from quantlab.core import NY
from quantlab.data import calendar

from .news_audit import panel_news_coverage, require_news_coverage
from .news_cli import write_outputs
from .news_signal import add_targets, news_features

REPOSITORY = "yumoxu/stocknet-dataset"
REVISION = "330708b5ddc359961078bef469f43f48992fd6e4"
SYMBOLS = ("AAPL", "MSFT", "JPM", "XOM")
FIRST, LAST = "2014-01-01", "2015-09-30"
VALIDATION_START, OLD_HOLDOUT_START = "2015-01-01", "2015-10-01"
PUBLIC_FEATURES = ("ret_1d", "ret_5d", "vol_20d", "rsi_14")


def blob_sha(data: bytes) -> str:
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def _get(url: str) -> bytes:
    request = Request(url, headers={"User-Agent": "QuantLab-public-data-research"})
    with urlopen(request, timeout=30) as response:
        data = response.read(2_000_001)
    if len(data) > 2_000_000:
        raise ValueError("Unexpectedly large public source file; inspect the dataset definition")
    return data


def fetch(output: Path) -> dict:
    """Download only the fixed subset, using public metadata and pinned raw URLs.

    No paid service or API key. Partial downloads have no completed manifest and
    cannot run. Data stays under the caller's local custom-data directory.
    """
    prefix = f"https://api.github.com/repos/{REPOSITORY}/contents"
    files = []
    for symbol in SYMBOLS:
        listing = json.loads(_get(f"{prefix}/tweet/preprocessed/{symbol}?ref={REVISION}"))
        files.extend({"path": row["path"], "sha": row["sha"], "size": row["size"]}
                     for row in listing if row["type"] == "file" and FIRST <= row["name"] <= LAST)
        row = json.loads(_get(f"{prefix}/price/raw/{symbol}.csv?ref={REVISION}"))
        files.append({"path": row["path"], "sha": row["sha"], "size": row["size"]})
    for name in ("README.md", "LICENSE"):
        row = json.loads(_get(f"{prefix}/{name}?ref={REVISION}"))
        files.append({"path": row["path"], "sha": row["sha"], "size": row["size"]})
    if not files or sum(row["size"] for row in files) > 20_000_000:
        raise ValueError("Unexpected source size; refusing an unbounded download")
    output.mkdir(parents=True, exist_ok=False)

    def download(row):
        data = _get(f"https://raw.githubusercontent.com/{REPOSITORY}/{REVISION}/{quote(row['path'], safe='/')}")
        if blob_sha(data) != row["sha"]:
            raise ValueError(f"Source hash mismatch: {row['path']}")
        path = output / "raw" / row["path"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(download, files))
    manifest = {"schema": 1, "repo": REPOSITORY, "commit": REVISION, "symbols": list(SYMBOLS),
                "first": FIRST, "last": LAST, "downloaded_at": datetime.now(UTC).isoformat(),
                "historical_first_seen_provided": False, "files": files}
    (output / "source_manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def verify(folder: Path) -> dict:
    manifest = json.loads((folder / "source_manifest.json").read_text())
    if manifest.get("schema") != 1 or manifest.get("repo") != REPOSITORY or manifest.get("commit") != REVISION:
        raise ValueError("Expected the pinned StockNet source manifest")
    if manifest.get("first") != FIRST or manifest.get("last") != LAST or tuple(manifest.get("symbols", [])) != SYMBOLS:
        raise ValueError("Dataset definition differs from the fixed development experiment")
    paths = set()
    for row in manifest["files"]:
        path = Path(row["path"])
        if path.is_absolute() or ".." in path.parts or row["path"] in paths:
            raise ValueError("Invalid or duplicate source path")
        paths.add(row["path"])
        data = (folder / "raw" / path).read_bytes()
        if blob_sha(data) != row["sha"]:
            raise ValueError(f"Source hash mismatch: {path}")
    for symbol in SYMBOLS:
        if f"price/raw/{symbol}.csv" not in paths or not any(p.startswith(f"tweet/preprocessed/{symbol}/") for p in paths):
            raise ValueError(f"Missing price/social component for {symbol}")
    return manifest


def price_features(raw: pd.DataFrame, sessions: pd.DatetimeIndex) -> tuple[pd.DataFrame, pd.Series]:
    """Compute all predictors from earlier sessions; adjusted open is used ONLY for labels.

    The archived Yahoo adjustment factor is not point-in-time vendor history.
    Return/RSI features are invariant to constant future rescalings. This still
    leaves historical revision and selected-stock biases, recorded in the result.
    """
    required = {"Date", "Open", "Close", "Adj Close"}
    if not required.issubset(raw.columns):
        raise ValueError(f"StockNet price file requires {sorted(required)}")
    prices = raw.copy()
    prices["Date"] = pd.to_datetime(prices["Date"], errors="raise")
    if prices.Date.duplicated().any():
        raise ValueError("Duplicate daily prices")
    prices = prices.set_index("Date").sort_index().reindex(sessions)
    for name in ("Open", "Close", "Adj Close"):
        prices[name] = pd.to_numeric(prices[name], errors="raise")
    adjusted = prices["Adj Close"].where(prices["Adj Close"] > 0)
    returns = adjusted.pct_change(fill_method=None)
    change = adjusted.diff()
    gain, loss = change.clip(lower=0).rolling(14).mean(), (-change.clip(upper=0)).rolling(14).mean()
    rsi = 100 - 100 / (1 + gain / loss)
    rsi = rsi.mask((loss == 0) & (gain > 0), 100).mask((loss == 0) & (gain == 0), 50)
    features = pd.DataFrame({"ret_1d": returns, "ret_5d": adjusted / adjusted.shift(5) - 1,
                             "vol_20d": returns.rolling(20).std(), "rsi_14": rsi}).shift(1)
    valid = (prices.Open > 0) & (prices.Close > 0) & (prices["Adj Close"] > 0)
    adjusted_open = (prices.Open * prices["Adj Close"] / prices.Close).where(valid)
    return features, adjusted_open


def read_posts(folder: Path, manifest: dict) -> pd.DataFrame:
    """Read original creation times without inventing historical first observation."""
    records = []
    ids = {symbol: i + 1 for i, symbol in enumerate(SYMBOLS)}
    for item in manifest["files"]:
        parts = Path(item["path"]).parts
        if parts[:2] != ("tweet", "preprocessed"):
            continue
        symbol = parts[2]
        if symbol not in ids:
            raise ValueError("Unexpected symbol in public subset")
        for line in (folder / "raw" / item["path"]).read_text().splitlines():
            if not line.strip():
                continue
            post = json.loads(line)
            text = post["text"]
            if not isinstance(text, list) or not all(isinstance(token, str) for token in text):
                raise ValueError("Expected StockNet preprocessed token lists")
            created = pd.to_datetime(post["created_at"], format="%a %b %d %H:%M:%S %z %Y", utc=True)
            if pd.isna(created):
                raise ValueError("Missing post creation timestamp")
            headline = " ".join(token for token in text if token.lower() not in {"rt", "at_user", "url"}).strip()
            if headline:
                records.append({"sid": ids[symbol], "headline": headline, "created_at": created})
    if not records:
        raise ValueError("No public social posts")
    posts = pd.DataFrame(records)
    posts["_day"] = posts.created_at.dt.tz_convert(NY).dt.date
    posts["_text"] = posts.headline.str.lower().str.replace(r"\s+", " ", regex=True)
    posts = posts.sort_values("created_at").drop_duplicates(["sid", "_day", "_text"])
    # This is an explicit estimate, not an observed timestamp or first_seen_at.
    posts["available_at"] = posts.created_at + pd.Timedelta(hours=24)
    posts["known_date"] = posts.available_at.dt.tz_convert(NY).dt.tz_localize(None).dt.normalize()
    return posts.drop(columns=["_day", "_text"]).reset_index(drop=True)


def build(folder: Path) -> tuple[pd.DataFrame, dict]:
    manifest = verify(folder)
    first, last = pd.Timestamp(FIRST), pd.Timestamp(LAST)
    warmup = first - pd.Timedelta(days=400)
    sessions = pd.DatetimeIndex(calendar.sessions_between(warmup.date(), last.date()))
    experiment_days = sessions[sessions >= first]
    posts = read_posts(folder, manifest)
    frames, opens = [], {}
    for sid, symbol in enumerate(SYMBOLS, start=1):
        raw = pd.read_csv(folder / "raw" / "price" / "raw" / f"{symbol}.csv")
        features, open_prices = price_features(raw, sessions)
        features = features.loc[experiment_days].copy()
        features["sid"] = sid
        frames.append(features.rename_axis("date").reset_index())
        opens[sid] = open_prices.loc[experiment_days]
    panel = pd.concat(frames, ignore_index=True).sort_values(["date", "sid"]).reset_index(drop=True)
    text_frames = []
    for day in experiment_days:
        previous = pd.Timestamp(calendar.prev_session(day.date()))
        visible = posts[posts.known_date <= previous]
        text = news_features(visible, day, list(range(1, len(SYMBOLS) + 1)))
        text["date"] = day
        text_frames.append(text.reset_index())
    panel = panel.merge(pd.concat(text_frames, ignore_index=True), on=["date", "sid"], validate="one_to_one")
    panel = add_targets(panel, pd.DataFrame(opens, index=experiment_days))
    return panel, {"dataset": "StockNet", "source_repo": REPOSITORY, "source_commit": REVISION,
                   "symbols": list(SYMBOLS), "source_files": len(manifest["files"]), "deduplicated_social_posts": len(posts),
                   "sid_mapping": {str(i + 1): symbol for i, symbol in enumerate(SYMBOLS)},
                   "sid_scope": "local StockNet subset IDs, not QuantLab security identifiers",
                   "source_manifest_sha256": hashlib.sha256((folder / "source_manifest.json").read_bytes()).hexdigest(),
                   "availability_basis": "creation_time_plus_24h_assumption", "historical_first_seen_provided": False,
                   "exploratory_public_data": True, "intended_recent_year_evaluated": False,
                   "limitations": ["Assumed arrival lag; no observed historical first-seen timestamps",
                                   "Four retrospectively selected stocks; not a point-in-time market universe",
                                   "Archived Yahoo price adjustments/revisions, not a point-in-time vendor snapshot",
                                   "Social posts, not a curated company-news corpus",
                                   "No costs, portfolio simulation, causal attribution, or significance claim",
                                   "Older development window only; the intended recent-year holdout is untouched"]}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    download = commands.add_parser("fetch", help="fetch the fixed public subset without paid credentials")
    download.add_argument("--output", type=Path, required=True)
    run = commands.add_parser("run", help="run the single fixed exploratory configuration; no final-test option")
    run.add_argument("--data", type=Path, required=True)
    run.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.command == "fetch":
        result = fetch(args.output)
        print(f"Fetched {len(result['files'])} pinned public files: {args.output}")
        return 0
    panel, metadata = build(args.data)
    coverage = panel_news_coverage(panel, VALIDATION_START, OLD_HOLDOUT_START)
    require_news_coverage(coverage)
    config = SimpleNamespace(validation_start=VALIDATION_START, test_start=OLD_HOLDOUT_START,
                             horizons=[1, 3, 5], alpha=10.0, evaluate_test=False)
    report = write_outputs(args.output, panel, config, metadata={**metadata, "news_coverage": coverage},
                           market_features=PUBLIC_FEATURES)
    report.update({"exploratory_public_data": True, "availability_basis": metadata["availability_basis"],
                   "intended_recent_year_evaluated": False})
    (args.output / "report.json").write_text(json.dumps(report, indent=2, allow_nan=False) + "\n")
    print(json.dumps({"output": str(args.output), "social_posts": metadata["deduplicated_social_posts"],
                      "market_rows": len(panel), "news_coverage": coverage,
                      "exploratory_public_data": True, "intended_recent_year_evaluated": False}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
