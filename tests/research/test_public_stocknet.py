"""Public-data experiment invariants; no network or external test dependencies."""
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.research.news_signal import normalize_news
from quantlab.research.public_stocknet import (
    FIRST,
    LAST,
    REPOSITORY,
    REVISION,
    SYMBOLS,
    blob_sha,
    main,
    price_features,
    read_posts,
    verify,
)


class PublicStocknetTests(unittest.TestCase):
    def test_same_day_and_future_prices_cannot_change_past_features(self):
        days = pd.bdate_range("2013-01-02", periods=80)
        close = 100 + np.arange(len(days)) * 0.1 + np.sin(np.arange(len(days)))
        raw = pd.DataFrame({"Date": days, "Open": close - 0.2, "Close": close, "Adj Close": close * 0.9})
        before, _ = price_features(raw, days)
        changed = raw.copy()
        changed.loc[50:, ["Open", "Close", "Adj Close"]] *= 5
        after, _ = price_features(changed, days)
        pd.testing.assert_frame_equal(before.iloc[:51], after.iloc[:51])
        self.assertFalse(before.iloc[51:].equals(after.iloc[51:]))

    def test_adjusted_open_is_a_label_input_and_missing_prices_are_not_filled(self):
        days = pd.bdate_range("2013-01-02", periods=3)
        raw = pd.DataFrame({"Date": [days[0], days[2]], "Open": [100, 120], "Close": [110, 130], "Adj Close": [55, 65]})
        _, opens = price_features(raw, days)
        self.assertEqual(opens.iloc[0], 50)
        self.assertTrue(pd.isna(opens.iloc[1]))
        self.assertEqual(opens.iloc[2], 60)

    def test_duplicate_price_days_fail(self):
        raw = pd.DataFrame({"Date": ["2014-01-02"] * 2, "Open": [100] * 2, "Close": [100] * 2, "Adj Close": [100] * 2})
        with self.assertRaises(ValueError):
            price_features(raw, pd.to_datetime(["2014-01-02"]))

    def test_creation_proxy_is_explicit_and_no_first_seen_is_invented(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            relative = "tweet/preprocessed/AAPL/2014-01-02"
            path = folder / "raw" / relative
            path.parent.mkdir(parents=True)
            record = {"text": ["CEO", "resigns"], "created_at": "Thu Jan 02 15:00:00 +0000 2014"}
            path.write_text(json.dumps(record) + "\n" + json.dumps(record) + "\n")
            posts = read_posts(folder, {"files": [{"path": relative}]})
            self.assertEqual(len(posts), 1)
            self.assertEqual(posts.available_at.iloc[0] - posts.created_at.iloc[0], pd.Timedelta(hours=24))
            self.assertNotIn("first_seen_at", posts)
            with self.assertRaisesRegex(ValueError, "first_seen_at"):
                normalize_news(posts)

    def test_source_integrity_is_verified_and_path_traversal_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            files = []
            for symbol in SYMBOLS:
                for relative in (f"price/raw/{symbol}.csv", f"tweet/preprocessed/{symbol}/2014-01-02"):
                    path = folder / "raw" / relative
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_bytes(b"fixture\n")
                    files.append({"path": relative, "sha": blob_sha(b"fixture\n")})
            manifest = {"schema": 1, "repo": REPOSITORY, "commit": REVISION, "symbols": list(SYMBOLS),
                        "first": FIRST, "last": LAST, "files": files}
            manifest_path = folder / "source_manifest.json"
            manifest_path.write_text(json.dumps(manifest))
            self.assertEqual(verify(folder)["commit"], REVISION)
            (folder / "raw" / files[0]["path"]).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "hash mismatch"):
                verify(folder)
            manifest["files"][0]["path"] = "../outside"
            manifest_path.write_text(json.dumps(manifest))
            with self.assertRaisesRegex(ValueError, "source path"):
                verify(folder)

    def test_public_runner_has_no_final_test_switch(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as error:
            main(["run", "--data", "unused", "--output", "unused", "--evaluate-test"])
        self.assertEqual(error.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
