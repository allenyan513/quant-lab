"""Offline provider contract tests: no API keys, network, or production data."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import pandas as pd

from quantlab.research.news_audit import audit_news, environment_status, panel_news_coverage, require_news_coverage
from quantlab.research.news_sources import SymbolHistory, fetch_fmp, prepare_fmp, timestamp


def history():
    return SymbolHistory(pd.DataFrame([
        {"symbol": "OLD", "sid": 1, "start_date": "2010-01-01", "end_date": "2020-12-31", "known_date": "2010-01-01"},
        {"symbol": "OLD", "sid": 2, "start_date": "2021-01-01", "end_date": None, "known_date": "2021-01-01"},
    ]))


def story(**changes):
    return {"symbol": "OLD", "publishedDate": "2019-03-08T15:00:00Z", "publisher": "fixture",
            "title": "Company reports earnings", "url": "https://example.invalid/story", **changes}


class Client:
    def __init__(self, pages):
        self.pages, self.calls = iter(pages), []

    def get(self, endpoint, **params):
        self.calls.append((endpoint, params))
        return next(self.pages)


class NewsSourceTests(unittest.TestCase):
    def capture(self, folder, rows=None, limit=250, max_pages=5):
        return fetch_fmp(Client([rows if rows is not None else [story()], []]), folder, ["OLD"], "2019-01-01", "2019-12-31",
                         limit=limit, max_pages=max_pages, now=lambda: "2026-12-02T15:00:00Z")

    def test_naive_provider_dates_require_verified_timezone(self):
        with self.assertRaises(ValueError):
            timestamp("2019-03-08 10:00:00")
        self.assertEqual(timestamp("2019-03-08 10:00:00", "America/New_York"), pd.Timestamp("2019-03-08T15:00:00Z"))
        with self.assertRaises(ValueError):
            timestamp(None)

    def test_reused_ticker_maps_to_its_historical_owner(self):
        mapping = history()
        self.assertEqual(mapping.resolve("old", "2019-03-08T15:00:00Z"), 1)
        self.assertEqual(mapping.resolve("OLD", "2024-03-08T15:00:00Z"), 2)
        with self.assertRaises(LookupError):
            mapping.resolve("OLD", "2009-03-08T15:00:00Z")

    def test_symbol_assignment_must_already_be_known(self):
        frame = history().frame.copy()
        frame.loc[frame.sid == 1, "known_date"] = pd.Timestamp("2020-01-01")
        with self.assertRaises(LookupError):
            SymbolHistory(frame).resolve("OLD", "2019-03-08T15:00:00Z")

    def test_symbol_overlap_is_rejected(self):
        frame = history().frame.copy()
        frame.loc[frame.sid == 1, "end_date"] = pd.Timestamp("2021-01-01")
        with self.assertRaises(ValueError):
            SymbolHistory(frame)

    def test_pagination_archives_actual_observation_and_filters(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "capture"
            client = Client([[story()], []])
            manifest = fetch_fmp(client, folder, ["old", "OLD"], "2019-01-01", "2019-12-31", limit=1,
                                 now=lambda: "2026-12-02T15:00:00Z")
            self.assertTrue(manifest["pagination_complete"])
            self.assertEqual(len(client.calls), 2)
            self.assertEqual(client.calls[0][1]["symbols"], "OLD")
            self.assertEqual(client.calls[1][1]["page"], 1)
            capture = json.loads((folder / "page_000.json").read_text())
            self.assertEqual(capture["observed_at"], "2026-12-02T15:00:00+00:00")
            self.assertNotIn("apikey", capture["request"])

    def test_page_cap_preserves_incomplete_archive_and_fails(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "capture"
            with self.assertRaisesRegex(ValueError, "Page cap"):
                self.capture(folder, limit=1, max_pages=1)
            self.assertTrue((folder / "page_000.json").exists())
            self.assertFalse(json.loads((folder / "manifest.json").read_text())["pagination_complete"])
            with self.assertRaises(ValueError):
                prepare_fmp(folder, history())

    def test_short_nonempty_page_does_not_imply_exhausted_pagination(self):
        with tempfile.TemporaryDirectory() as root:
            client = Client([[story()], [story(title="Second event")], []])
            report = fetch_fmp(client, Path(root) / "capture", ["OLD"], "2019-01-01", "2019-12-31",
                               limit=250, now=lambda: "2026-12-02T15:00:00Z")
            self.assertEqual(report["records"], 2)
            self.assertEqual(len(client.calls), 3)

    def test_repeated_page_is_not_treated_as_complete(self):
        with tempfile.TemporaryDirectory() as root:
            with self.assertRaisesRegex(ValueError, "repeated"):
                fetch_fmp(Client([[story()], [story()]]), Path(root) / "capture", ["OLD"], "2019-01-01", "2019-12-31", limit=1)

    def test_invalid_response_shape_is_not_silently_accepted(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "capture"
            with self.assertRaises(ValueError):
                fetch_fmp(Client([{"error": "invalid"}]), folder, ["OLD"], "2019-01-01", "2019-12-31")
            self.assertFalse(json.loads((folder / "manifest.json").read_text())["pagination_complete"])

    def test_existing_capture_cannot_be_overwritten(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "capture"
            self.capture(folder)
            with self.assertRaises(FileExistsError):
                self.capture(folder)

    def test_preparation_never_backdates_first_observation(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "capture"
            self.capture(folder)
            news, audit = prepare_fmp(folder, history())
            self.assertEqual(news.sid.tolist(), [1])
            self.assertEqual(news.first_seen_at.iloc[0], pd.Timestamp("2026-12-02T15:00:00Z"))
            self.assertEqual(news.known_date.iloc[0], pd.Timestamp("2026-12-02"))
            self.assertEqual(news.availability_basis.iloc[0], "local_capture")
            self.assertFalse(audit["historical_first_seen_provided"])

    def test_bad_or_unknown_rows_are_counted_in_rejection_audit(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "capture"
            self.capture(folder, [story(), story(symbol="UNKNOWN"), story(publishedDate="2027-01-01T00:00:00Z")])
            news, audit = prepare_fmp(folder, history())
            self.assertEqual(len(news), 1)
            self.assertEqual(audit["input_records"], 3)
            self.assertEqual(audit["rejected_records"], 2)

    def test_modified_archive_is_rejected(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "capture"
            self.capture(folder)
            path = folder / "page_000.json"
            payload = json.loads(path.read_text())
            payload["records"][0]["title"] = "Retrospectively changed"
            path.write_text(json.dumps(payload))
            with self.assertRaisesRegex(ValueError, "does not match"):
                prepare_fmp(folder, history())

    def test_old_publications_fetched_now_fail_historical_coverage(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "capture"
            self.capture(folder)
            news, _ = prepare_fmp(folder, history())
            report = audit_news(news, "2024-12-01", "2025-12-01")
            self.assertEqual(report["publication_years"], {"2019": 1})
            self.assertEqual(report["availability_years"], {"2026": 1})
            self.assertFalse(report["ready_for_historical_baseline"])
            self.assertEqual(report["coverage"]["train"]["eligible_news_rows"], 0)

    def test_audit_reports_provenance_and_actual_decision_coverage(self):
        rows = pd.DataFrame([
            {"sid": 1, "headline": "First event", "source": "fixture", "published_at": "2023-06-01T15:00:00Z",
             "first_seen_at": "2023-06-01T15:01:00Z", "availability_basis": "provider_first_seen"},
            {"sid": 1, "headline": "Second event", "source": "fixture", "published_at": "2025-06-02T15:00:00Z",
             "first_seen_at": "2025-06-02T15:01:00Z", "availability_basis": "provider_first_seen"},
        ])
        report = audit_news(rows, "2024-12-01", "2025-12-01")
        self.assertTrue(report["ready_for_historical_baseline"])
        rows = rows.drop(columns="availability_basis")
        self.assertFalse(audit_news(rows, "2024-12-01", "2025-12-01")["ready_for_historical_baseline"])

    def test_long_holiday_delay_can_expire_a_story(self):
        rows = pd.DataFrame([{"sid": 1, "headline": "Holiday event", "source": "fixture",
                              "published_at": "2025-11-27T15:00:00Z", "first_seen_at": "2025-11-27T15:01:00Z",
                              "availability_basis": "provider_first_seen"}])
        report = audit_news(rows, "2024-12-01", "2025-12-01")
        self.assertEqual(report["expired_before_first_eligible_decision"], 1)

    def test_empty_news_is_a_blocker_not_a_model_result(self):
        rows = pd.DataFrame(columns=["sid", "headline", "source", "published_at", "first_seen_at"])
        self.assertFalse(audit_news(rows, "2024-12-01", "2025-12-01")["ready_for_historical_baseline"])
        panel = pd.DataFrame({"date": pd.to_datetime(["2023-06-01", "2025-06-02", "2026-06-01"]),
                              "sid": [1, 1, 1], "news_count": [0.0, 0.0, 99.0]})
        coverage = panel_news_coverage(panel, "2024-12-01", "2025-12-01")
        self.assertNotIn("test", coverage)
        with self.assertRaisesRegex(ValueError, "No usable news"):
            require_news_coverage(coverage)

    def test_environment_report_does_not_expose_secrets(self):
        config = SimpleNamespace(fmp_api_key="never-print-this-key", data_origin="https://example.invalid?token=secret", read_token="secret")
        with tempfile.TemporaryDirectory() as root:
            report = environment_status(Path(root), config)
            serialized = json.dumps(report)
            self.assertTrue(report["fmp_key_configured"])
            self.assertNotIn("never-print", serialized)
            self.assertNotIn("token=", serialized)
            self.assertFalse(report["market_cache_present"])


if __name__ == "__main__":
    unittest.main()
