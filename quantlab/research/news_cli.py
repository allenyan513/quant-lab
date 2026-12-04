"""Company-news baseline: python -m quantlab.research.news_cli --help.

Demo is synthetic and needs only numpy/pandas. Real data uses QuantLab's store,
custom-data interface, and study registry. FMP capture is optional and requires
your configured API access; it does not supply historical first-seen timestamps.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.core import NY

from .news_audit import audit_news, environment_status, panel_news_coverage, require_news_coverage
from .news_baseline import Split, compare
from .news_signal import MARKET_FEATURES, add_targets, build_panel, news_features, normalize_news


def demo_panel() -> pd.DataFrame:
    """Deliberately artificial event/return relationship to exercise plumbing.

    This is NOT evidence of market predictability. Uses the checked-in exchange
    calendar, six invented securities, and a fixed seed; touches no real data.
    """
    from quantlab.data.calendar import sessions_between

    rng = np.random.default_rng(42)
    days = pd.DatetimeIndex(sessions_between(pd.Timestamp("2022-01-03").date(), pd.Timestamp("2026-11-30").date()))
    sids = list(range(1, 7))
    raw, moves = [], np.zeros((len(days), len(sids)))
    for i, day in enumerate(days[:-1]):
        for j, sid in enumerate(sids):
            sign = int(rng.choice([-1, 0, 0, 1]))
            if not sign:
                continue
            observed = day.tz_localize(NY) - pd.Timedelta(hours=9)
            headline = "CEO resigns unexpectedly" if sign < 0 else "Company raises revenue guidance"
            raw.append({"sid": sid, "headline": f"Issuer {sid}: {headline}", "source": "synthetic",
                        "published_at": observed.isoformat(), "first_seen_at": observed.isoformat()})
            moves[i, j] = sign * 0.008
    news = normalize_news(pd.DataFrame(raw))
    daily = rng.normal(0, 0.012, size=moves.shape) + moves
    prices = np.full_like(daily, 100.0)
    for i in range(1, len(days)):
        prices[i] = prices[i - 1] * (1 + daily[i - 1])
    frames = []
    for day in days:
        previous = days[days < day]
        visible_through = previous[-1] if len(previous) else day - pd.Timedelta(days=1)
        visible = news[news["known_date"] <= visible_through]
        frame = news_features(visible, day, sids)
        for col in MARKET_FEATURES:
            frame[col] = rng.normal(size=len(sids))
        frame["date"] = day
        frames.append(frame.reset_index())
    return add_targets(pd.concat(frames, ignore_index=True), pd.DataFrame(prices, index=days, columns=sids))


def _git() -> dict:
    root = Path(__file__).resolve().parents[2]

    def read(*args):
        result = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, check=False)
        return result.stdout.strip() if result.returncode == 0 else None

    sources = [*Path(__file__).parent.glob("news*.py"), Path(__file__).with_name("public_stocknet.py")]
    hashes = {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest()
              for path in sorted(set(sources)) if path.is_file()}
    return {"commit": read("rev-parse", "HEAD"), "dirty": bool(read("status", "--porcelain")), "source_sha256": hashes}


def write_outputs(folder: Path, panel: pd.DataFrame, args, synthetic=False, metadata=None,
                  market_features=MARKET_FEATURES) -> dict:
    """Write diagnostics and frozen model parameters; never export held-out labels by default."""
    report, predictions, models = compare(panel, Split(args.validation_start, args.test_start),
                                         tuple(args.horizons), args.alpha, args.evaluate_test, market_features)
    folder.mkdir(parents=True, exist_ok=True)
    for name in ("report.json", "predictions.csv", "models.json", "manifest.json"):
        if (folder / name).exists():
            raise ValueError(f"Refusing to overwrite an experiment: {folder / name}")
    report["synthetic"] = synthetic
    manifest = {"schema": 1, "created_at": datetime.now(UTC).isoformat(), "code": _git(),
                "synthetic": synthetic, "panel_rows": len(panel), "first": str(panel.date.min().date()),
                "last": str(panel.date.max().date()), "split": report["split"], "horizons": args.horizons,
                "alpha": args.alpha, "text_encoder": "blake2b unigram hashing, 32 buckets; fixed event keywords",
                "pretrained_model": None, "test_evaluated": args.evaluate_test,
                "execution": "09:00 Eastern decision; same-session open to open+h; adjusted-price return labels",
                "limitations": ["No transaction costs or portfolio simulation in prediction diagnostics",
                                "News availability is conservatively gated by DataPortal's session dates",
                                "Exact headline deduplication only; no semantic story clustering",
                                "No causal attribution, significance claim, or model-selection conclusion"],
                **(metadata or {})}
    for name, data in (("report.json", report), ("models.json", models), ("manifest.json", manifest)):
        (folder / name).write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    predictions.to_csv(folder / "predictions.csv", index=False)
    return report


def _options(parser):
    parser.add_argument("--validation-start", default="2024-12-01")
    parser.add_argument("--test-start", default="2025-12-01")
    parser.add_argument("--horizons", nargs="+", type=int, default=[1, 3, 5])
    parser.add_argument("--alpha", type=float, default=10.0)
    parser.add_argument("--evaluate-test", action="store_true", help="explicitly open the final holdout; do this once after freezing the design")


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="synthetic pipeline smoke test; no market-performance claims")
    demo.add_argument("--output", type=Path, required=True)
    _options(demo)
    ingest = commands.add_parser("import-news", help="validate historical CSV and save your own data/mine table")
    ingest.add_argument("csv", type=Path)
    ingest.add_argument("--data-root", type=Path, default=Path("data"))
    ingest.add_argument("--name", default="company_news")
    doctor = commands.add_parser("doctor", help="check local data/dependency readiness without exposing credentials")
    doctor.add_argument("--data-root", type=Path, default=Path("data"))
    doctor.add_argument("--output", type=Path)
    fetch = commands.add_parser("fetch-fmp", help="capture raw FMP stock-news pages with honest local observation times")
    fetch.add_argument("--symbols", nargs="+", required=True)
    fetch.add_argument("--first", required=True)
    fetch.add_argument("--last", required=True)
    fetch.add_argument("--output", type=Path, required=True)
    fetch.add_argument("--max-pages", type=int, default=5)
    fetch.add_argument("--limit", type=int, default=250)
    prepare = commands.add_parser("prepare-fmp", help="map a complete raw FMP capture using dated ticker assignments")
    prepare.add_argument("archive", type=Path)
    prepare.add_argument("--symbol-history", type=Path, required=True)
    prepare.add_argument("--source-timezone", help="verified provider timezone; required if publication strings lack offsets")
    prepare.add_argument("--output", type=Path, required=True, help="new directory for prepared CSV and audit")
    audit = commands.add_parser("audit-news", help="check timestamp provenance and split coverage before importing/training")
    audit.add_argument("csv", type=Path)
    audit.add_argument("--output", type=Path, required=True)
    audit.add_argument("--lookback-days", type=int, default=3)
    audit.add_argument("--validation-start", default="2024-12-01")
    audit.add_argument("--test-start", default="2025-12-01")
    symbols = commands.add_parser("export-symbols", help="export official historical provider tickers through DataPortal")
    symbols.add_argument("--data-root", type=Path, default=Path("data"))
    symbols.add_argument("--output", type=Path, required=True)
    run = commands.add_parser("run", help="compare baselines on official market data and your imported news")
    run.add_argument("--data-root", type=Path, default=Path("data"))
    run.add_argument("--news-table", default="company_news")
    run.add_argument("--first", required=True)
    run.add_argument("--last", required=True, help="last data/label date; does not silently use newer prices")
    run.add_argument("--lookback-days", type=int, default=3)
    run.add_argument("--register", action="store_true", help="register/upload this settled study; otherwise local trial only")
    _options(run)
    args = parser.parse_args(argv)
    if args.command in ("doctor", "fetch-fmp", "prepare-fmp", "audit-news", "export-symbols"):
        return _source_command(args)
    if args.command == "demo":
        report = write_outputs(args.output, demo_panel(), args, synthetic=True)
        print(f"SYNTHETIC demonstration only. Test evaluated: {report['test_evaluated']}. Files: {args.output}")
        return 0
    if args.command == "import-news":
        from quantlab.data import mine

        news = normalize_news(pd.read_csv(args.csv))
        destination = mine.path(args.name, args.data_root)
        if destination.exists():
            raise ValueError(f"{destination} already exists; choose a new versioned --name")
        mine.save(args.name, news, args.data_root)
        manifest = {"source_file": args.csv.name, "source_sha256": hashlib.sha256(args.csv.read_bytes()).hexdigest(),
                    "rows_after_deduplication": len(news), "availability": "max(published_at, first_seen_at)",
                    "imported_at": datetime.now(UTC).isoformat()}
        destination.with_suffix(".manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
        print(f"Imported {len(news)} deduplicated news rows: {destination}")
        return 0

    from quantlab.core import settings
    from quantlab.data import mine
    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store
    from quantlab.research.experiments import study

    config = replace(settings.load(), data_root=args.data_root)
    store = Store(args.data_root)
    params = {k: str(v) if isinstance(v, Path) else v for k, v in vars(args).items()}
    news_path = mine.path(args.news_table, args.data_root)
    params["news_sha256"] = hashlib.sha256(news_path.read_bytes()).hexdigest()
    with study("short_news_baseline", params=params, store=store, settings=config, register=args.register) as experiment:
        portal = DataPortal(store)
        availability = audit_news(portal.mine(args.news_table), args.validation_start, args.test_start, args.lookback_days)
        _save_json(experiment.run_dir / "news_audit.json", availability)
        if not availability["ready_for_historical_baseline"]:
            raise ValueError("News availability audit failed: " + "; ".join(availability["blockers"]))
        panel = build_panel(portal, args.news_table, args.first, args.last,
                            tuple(args.horizons), args.lookback_days)
        coverage = panel_news_coverage(panel, args.validation_start, args.test_start, args.evaluate_test)
        require_news_coverage(coverage)
        report = write_outputs(experiment.run_dir, panel, args, metadata={"data_version": store.version,
                               "news_table": args.news_table, "news_sha256": params["news_sha256"],
                               "lookback_days": args.lookback_days, "news_coverage": coverage,
                               "availability_basis": availability["availability_basis"]})
        experiment.summary = report
        print(f"Study files: {experiment.run_dir}. Test evaluated: {report['test_evaluated']}")
    return 0


def _save_json(path: Path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, allow_nan=False)
        handle.write("\n")


def _source_command(args) -> int:
    from quantlab.core import settings
    from quantlab.research.news_sources import SymbolHistory, fetch_fmp, prepare_fmp

    if args.command == "doctor":
        status = environment_status(args.data_root, settings.load())
        if args.output:
            _save_json(args.output, status)
        print(json.dumps(status, indent=2))
        return 0
    if args.command == "audit-news":
        report = audit_news(pd.read_csv(args.csv), args.validation_start, args.test_start, args.lookback_days)
        _save_json(args.output, report)
        print(json.dumps(report, indent=2))
        return 0 if report["ready_for_historical_baseline"] else 2
    if args.command == "prepare-fmp":
        history = SymbolHistory(pd.read_csv(args.symbol_history))
        news, report = prepare_fmp(args.archive, history, args.source_timezone)
        args.output.mkdir(parents=True, exist_ok=False)
        news.to_csv(args.output / "news.csv", index=False)
        _save_json(args.output / "preparation_audit.json", report)
        print(f"Prepared {len(news)} rows; rejected {report['rejected_records']}. Audit: {args.output}")
        return 0 if not report["rejected_records"] else 2
    if args.command == "fetch-fmp":
        config = settings.load()
        if not config.fmp_api_key:
            raise ValueError("FMP_API_KEY is not configured. Set it in your private .env; do not paste it into chat or commit it.")
        from quantlab.data.fmp import FmpClient

        with FmpClient(config.fmp_api_key, rate=config.fmp_rate, budget_bytes=int(config.fmp_budget_gb * 1e9)) as client:
            report = fetch_fmp(client, args.output, args.symbols, args.first, args.last,
                               limit=args.limit, max_pages=args.max_pages)
        print(f"Captured {report['records']} records in {len(report['pages'])} pages: {args.output}")
        return 0

    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store

    frame = DataPortal(Store(args.data_root)).table("symbols", columns=["sid", "start_date", "end_date", "symbol_fmp", "known_date"])
    frame = frame.rename(columns={"symbol_fmp": "symbol"})
    SymbolHistory(frame)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x", encoding="utf-8") as handle:
        frame.to_csv(handle, index=False)
    print(f"Exported {len(frame)} historical ticker assignments: {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
