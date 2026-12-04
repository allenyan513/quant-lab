"""Leakage and executable-label checks; runnable with unittest or the normal pytest suite."""
import argparse
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from quantlab.research.news_baseline import Ridge, Split, compare
from quantlab.research.news_cli import write_outputs
from quantlab.research.news_signal import (
    MARKET_FEATURES,
    NEWS_FEATURES,
    add_targets,
    build_panel,
    news_features,
    normalize_news,
)


def article(**overrides):
    return {"sid": 1, "headline": "CEO resigns unexpectedly", "source": "test",
            "published_at": "2024-03-08T10:00:00-05:00", "first_seen_at": "2024-03-08T10:01:00-05:00",
            **overrides}


def panel():
    dates = pd.bdate_range("2023-01-02", "2026-01-15")
    rows = pd.MultiIndex.from_product([dates, [1, 2, 3]], names=["date", "sid"]).to_frame(index=False)
    rng = np.random.default_rng(9)
    for col in (*MARKET_FEATURES, *NEWS_FEATURES):
        rows[col] = rng.normal(size=len(rows))
    opens = pd.DataFrame(100 * np.exp(np.cumsum(rng.normal(0, 0.01, (len(dates), 3)), axis=0)),
                         index=dates, columns=[1, 2, 3])
    return add_targets(rows, opens)


class NewsSignalTests(unittest.TestCase):
    def test_later_observation_controls_availability_across_dst(self):
        news = normalize_news(pd.DataFrame([article(first_seen_at="2024-03-11T01:00:00-04:00")]))
        self.assertEqual(news.known_date.iloc[0], pd.Timestamp("2024-03-11"))
        early = news_features(news, "2024-03-08", [1])
        late = news_features(news, "2024-03-12", [1])
        self.assertEqual(early.news_count.iloc[0], 0)
        self.assertGreater(late.news_count.iloc[0], 0)

    def test_ambiguous_timestamps_and_bad_identifiers_are_rejected(self):
        for override in ({"published_at": "2024-03-08 10:00"}, {"first_seen_at": None}, {"sid": 1.5},
                         {"sid": None}, {"source": " "}, {"headline": None}):
            with self.subTest(override=override), self.assertRaises((ValueError, TypeError)):
                normalize_news(pd.DataFrame([article(**override)]))

    def test_duplicate_headlines_use_earliest_available_version(self):
        news = normalize_news(pd.DataFrame([article(headline="CEO RESIGNS unexpectedly!", source="syndicated",
                                                    first_seen_at="2024-03-09T10:00:00Z"), article()]))
        self.assertEqual(len(news), 1)
        self.assertEqual(news.source.iloc[0], "test")

    def test_same_headline_for_different_companies_is_kept(self):
        self.assertEqual(len(normalize_news(pd.DataFrame([article(), article(sid=2)]))), 2)

    def test_repeated_event_on_a_later_publication_day_is_not_a_duplicate(self):
        later = article(published_at="2025-03-08T15:00:00Z", first_seen_at="2025-03-08T15:01:00Z")
        self.assertEqual(len(normalize_news(pd.DataFrame([article(), later]))), 2)

    def test_empty_news_and_unknown_sid_produce_zero_features(self):
        empty = normalize_news(pd.DataFrame(columns=article().keys()))
        self.assertEqual(float(news_features(empty, "2024-03-11", [1]).to_numpy().sum()), 0)
        news = normalize_news(pd.DataFrame([article(sid=2)]))
        self.assertEqual(float(news_features(news, "2024-03-11", [1]).to_numpy().sum()), 0)

    def test_news_exact_time_gate_and_trailing_window(self):
        news = normalize_news(pd.DataFrame([article(first_seen_at="2024-03-11T13:00:00Z")]))  # 09:00 EDT
        self.assertEqual(news_features(news, "2024-03-11", [1]).news_count.iloc[0], 0)
        self.assertGreater(news_features(news, "2024-03-12", [1]).news_count.iloc[0], 0)
        self.assertEqual(news_features(news, "2024-03-20", [1]).news_count.iloc[0], 0)

    def test_labels_start_at_open_and_count_exchange_sessions(self):
        days = pd.to_datetime(["2024-03-08", "2024-03-11", "2024-03-12", "2024-03-13"])
        prices = pd.DataFrame({1: [100, 110, np.nan, 150]}, index=days)
        rows = pd.DataFrame({"date": days, "sid": 1})
        labeled = add_targets(rows, prices, horizons=(1, 3))
        self.assertAlmostEqual(labeled.return_1d.iloc[0], 0.1)
        self.assertEqual(labeled.exit_1d.iloc[0], days[1])
        self.assertAlmostEqual(labeled.return_3d.iloc[0], 0.5)
        self.assertTrue(pd.isna(labeled.return_1d.iloc[1]))
        self.assertTrue(pd.isna(labeled.return_1d.iloc[-1]))

    def test_invalid_horizon_and_unsorted_sessions_fail(self):
        prices = pd.DataFrame({1: [100, 101]}, index=pd.to_datetime(["2024-01-02", "2024-01-03"]))
        rows = pd.DataFrame({"date": prices.index, "sid": 1})
        with self.assertRaises(ValueError):
            add_targets(rows, prices, (0,))
        with self.assertRaises(ValueError):
            add_targets(rows, prices.iloc[::-1])

    def test_overlapping_answers_are_purged_at_both_boundaries(self):
        rows = panel()
        masks = Split("2024-01-01", "2025-01-01").masks(rows, 5)
        self.assertTrue((rows.loc[masks["train"], "exit_5d"] < pd.Timestamp("2024-01-01")).all())
        self.assertTrue((rows.loc[masks["validation"], "exit_5d"] < pd.Timestamp("2025-01-01")).all())
        crossing = (rows.date < pd.Timestamp("2024-01-01")) & (rows.exit_5d >= pd.Timestamp("2024-01-01"))
        self.assertTrue(crossing.any())
        self.assertFalse(masks["train"][crossing].any())

    def test_imputation_and_scaling_are_fitted_on_training_only(self):
        x = pd.DataFrame({"a": [0.0, np.nan, 2.0], "all_missing": [np.nan] * 3})
        fitted = Ridge.fit(x, pd.Series([0.0, 1.0, 2.0]))
        self.assertEqual(fitted.mean.tolist(), [1.0, 0.0])
        before = fitted.mean.copy()
        self.assertTrue(np.isfinite(fitted.predict(pd.DataFrame({"a": [1e12], "all_missing": [np.nan]}))).all())
        np.testing.assert_array_equal(before, fitted.mean)

    def test_test_values_do_not_change_training_or_validation_results(self):
        rows = panel()
        split = Split("2024-01-01", "2025-01-01")
        report, predictions, models = compare(rows, split, horizons=(1,))
        changed = rows.copy()
        test = changed.date >= pd.Timestamp("2025-01-01")
        changed.loc[test, list(MARKET_FEATURES) + list(NEWS_FEATURES)] = 1e20
        changed.loc[test, "return_1d"] = np.nan
        report2, predictions2, models2 = compare(changed, split, horizons=(1,))
        self.assertEqual(report, report2)
        self.assertEqual(models, models2)
        pd.testing.assert_frame_equal(predictions, predictions2)
        self.assertEqual(set(predictions.partition), {"validation"})
        self.assertFalse(report["test_evaluated"])
        opened, pred, _ = compare(rows, split, horizons=(1,), evaluate_test=True)
        self.assertTrue(opened["test_evaluated"])
        self.assertEqual(set(pred.partition), {"validation", "test"})

    def test_output_manifest_marks_synthetic_and_refuses_overwrite(self):
        args = argparse.Namespace(validation_start="2024-01-01", test_start="2025-01-01",
                                  horizons=[1], alpha=10.0, evaluate_test=False)
        with tempfile.TemporaryDirectory() as folder, patch("quantlab.research.news_cli._git", return_value={}):
            write_outputs(Path(folder), panel(), args, synthetic=True)
            manifest = json.loads((Path(folder) / "manifest.json").read_text())
            self.assertTrue(manifest["synthetic"])
            self.assertFalse(manifest["test_evaluated"])
            self.assertIsNone(manifest["pretrained_model"])
            self.assertEqual(set(pd.read_csv(Path(folder) / "predictions.csv").partition), {"validation"})
            with self.assertRaises(ValueError):
                write_outputs(Path(folder), panel(), args)

    def test_adapter_uses_dated_features_and_mine_not_future_inputs(self):
        days = pd.to_datetime(["2024-03-08", "2024-03-11", "2024-03-12"])
        news = normalize_news(pd.DataFrame([article(first_seen_at="2024-03-11T01:00:00-04:00")]))
        reads = []

        class Dated:
            def __init__(self, day):
                self.day = pd.Timestamp(day)

            def features(self, names, on, grid):
                reads.append(("features", on, grid))
                return pd.DataFrame(0.0, index=pd.Index([1], name="sid"), columns=names)

            def mine(self, name):
                reads.append(("mine", self.day, name))
                return news[news.known_date < self.day]

        class Portal:
            def sessions(self, first, last):
                return [day.date() for day in days]

            def at(self, day):
                return Dated(day)

            def price_matrix(self, field, first, last, adjust):
                self_test.assertEqual((field, adjust), ("open", "total"))
                return pd.DataFrame({1: [100.0, 110.0, 120.0]}, index=days)

        self_test = self
        result = build_panel(Portal(), "company_news", days[0], days[-1], horizons=(1,))
        self.assertEqual(result.news_count.iloc[0], 0)
        self.assertEqual(result.news_count.iloc[1], 0)
        self.assertGreater(result.news_count.iloc[2], 0)
        self.assertAlmostEqual(result.return_1d.iloc[0], 0.1)
        self.assertEqual(sum(read[0] == "features" for read in reads), 3)
        self.assertEqual(sum(read[0] == "mine" for read in reads), 3)


def test_news_import_with_actual_store_and_portal(fresh_store):
    """Full-suite integration: exercise real Parquet serialization and portal date filtering."""
    from datetime import date

    from quantlab.data import mine
    from quantlab.data.portal import DataPortal

    news = normalize_news(pd.DataFrame([article(first_seen_at="2024-03-11T01:00:00-04:00")]))
    mine.save("news_visibility_test", news, fresh_store.root)
    portal = DataPortal(fresh_store)
    assert portal.at(date(2024, 3, 11)).mine("news_visibility_test").empty
    visible = portal.at(date(2024, 3, 12)).mine("news_visibility_test")
    assert len(visible) == 1
    assert visible.available_at.iloc[0] == news.available_at.iloc[0]


if __name__ == "__main__":
    unittest.main()
