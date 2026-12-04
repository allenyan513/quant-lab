"""Availability and coverage audits, kept separate from model performance.

Publication coverage is not availability coverage. The daily portal gate can
delay weekend stories and some news can expire from a short lookback entirely.
This audit makes those exclusions visible before training a news model.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pandas as pd

from quantlab.core import NY
from quantlab.data import calendar

from .news_signal import normalize_news


def audit_news(raw: pd.DataFrame, validation_start: str, test_start: str, lookback_days=3) -> dict:
    news = normalize_news(raw)
    validation, test = pd.Timestamp(validation_start), pd.Timestamp(test_start)
    if validation >= test or lookback_days < 1:
        raise ValueError("Use ordered validation/test dates and a positive news lookback")
    eligible_dates, expired = [], []
    for row in news.itertuples():
        known = row.known_date.date()
        first_close = known if calendar.is_session(known) else calendar.next_session(known)
        decision_day = calendar.next_session(first_close)
        decision = pd.Timestamp(decision_day).tz_localize(NY) + pd.Timedelta(hours=9)
        eligible_dates.append(pd.Timestamp(decision_day))
        expired.append(decision - row.available_at > pd.Timedelta(days=lookback_days))
    dates = pd.Series(pd.to_datetime(eligible_dates), index=news.index)
    expired = pd.Series(expired, index=news.index, dtype=bool)
    partitions = {"train": dates < validation, "validation": (dates >= validation) & (dates < test), "test": dates >= test}
    coverage = {name: {"eligible_news_rows": int((mask & ~expired).sum()),
                       "unique_sids": int(news.loc[mask & ~expired, "sid"].nunique())}
                for name, mask in partitions.items()}
    lag = (news.first_seen_at - news.published_at).dt.total_seconds() / 86400
    basis = news["availability_basis"].fillna("unspecified") if "availability_basis" in news else pd.Series("unspecified", index=news.index)
    blockers = []
    for name in ("train", "validation"):
        if not coverage[name]["eligible_news_rows"]:
            blockers.append(f"No usable news in the {name} partition under the actual availability timestamps")
    if (basis == "unspecified").any():
        blockers.append("Some first_seen_at timestamps lack provenance; document their source before treating the study as audited")
    if not basis.isin(["provider_first_seen", "local_capture", "unspecified"]).all():
        blockers.append("Unsupported availability_basis; publication-time proxies are not accepted as observed historical news")
    return {"schema": 1, "rows_after_deduplication": len(news), "lookback_days": lookback_days,
            "split": {"validation_start": validation_start, "test_start": test_start},
            "coverage": coverage, "expired_before_first_eligible_decision": int(expired.sum()),
            "publication_years": {str(k): int(v) for k, v in news.published_at.dt.year.value_counts().sort_index().items()},
            "availability_years": {str(k): int(v) for k, v in news.available_at.dt.year.value_counts().sort_index().items()},
            "availability_basis": {str(k): int(v) for k, v in basis.value_counts().items()},
            "observation_lag_days_median": float(lag.median()) if len(lag) else None,
            "blockers": blockers, "ready_for_historical_baseline": not blockers,
            "note": "Coverage and declared provenance only; provider revisions and timestamps still require source verification. No test-year returns are evaluated."}


def panel_news_coverage(panel: pd.DataFrame, validation_start: str, test_start: str, evaluate_test=False) -> dict:
    """Check usable news inside the actual market universe; final-year diagnostics remain closed."""
    dates = pd.to_datetime(panel["date"])
    validation, test = pd.Timestamp(validation_start), pd.Timestamp(test_start)
    if validation >= test:
        raise ValueError("validation_start must precede test_start")
    partitions = {"train": dates < validation, "validation": (dates >= validation) & (dates < test)}
    if evaluate_test:
        partitions["test"] = dates >= test
    coverage = {}
    for name, mask in partitions.items():
        rows = panel.loc[mask]
        has_news = rows.news_count > 0
        coverage[name] = {"market_rows": len(rows), "rows_with_news": int(has_news.sum()),
                          "news_fraction": float(has_news.mean()) if len(rows) else None,
                          "sids_with_news": int(rows.loc[has_news, "sid"].nunique())}
    return coverage


def require_news_coverage(coverage: dict) -> None:
    for name in ("train", "validation"):
        if coverage[name]["rows_with_news"] == 0:
            raise ValueError(f"No usable news in the {name} market rows. Audit historical availability and SID coverage before training.")


def environment_status(data_root: Path, config) -> dict:
    """Read-only status without printing API keys, URLs with tokens, or database strings."""
    required = ("pandas", "numpy", "pyarrow", "duckdb", "httpx", "psycopg", "google.cloud.storage")
    missing = []
    for module in required:
        try:
            found = importlib.util.find_spec(module)
        except (ModuleNotFoundError, ValueError):
            found = None
        if found is None:
            missing.append(module)
    root = Path(data_root)
    market_present = (root / "CURRENT").is_file() and any((root / "manifests").glob("*.json"))
    return {"data_root": str(root), "missing_application_dependencies": missing,
            "fmp_key_configured": bool(config.fmp_api_key), "market_origin_configured": bool(config.data_origin),
            "market_read_access_configured": bool(config.read_token), "market_cache_present": market_present,
            "custom_news_tables": sorted(path.stem for path in (root / "mine").glob("*.parquet")),
            "credentials_are_not_included": True,
            "next_steps": (["Install project dependencies with uv sync"] if missing else [])
                          + (["Pull the shared market data with uv run ql data pull"] if not market_present else [])
                          + (["Configure a news provider or supply an audited historical news file"] if not config.fmp_api_key else [])}
