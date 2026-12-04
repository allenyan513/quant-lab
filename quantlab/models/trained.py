"""Trained model: file format, storage, scoring.

The long-term rating model is a few lines of formula, written in the module. The short-term trading signal model is a big pile of trained decision trees, kept in a file:

    <data dir>/models/<version>/model.json.gz

Rules (set by Allen 2026-11-22):
- **One file per version, never changed once written**. Retraining = a new version number (short_v2 ...) and a new model module.
- The model module hard-codes this file's sha256 (MODEL_SHA256). It is checked on read and a mismatch is an error: if the file were swapped, ratings would change silently,
  and published ratings must not change.
- The file is not in git. Train on the laptop (research/02_grades_short/short_train.py), then upload to the cloud bucket.
- Scoring does not depend on LightGBM: at training time the trees are exported to a few arrays, and here numpy walks the trees itself. The online image does not need LightGBM installed;
  the tests compare against LightGBM's own predictions one by one (tests/research/test_trained.py).

File contents (JSON): format, version, features (column order is the training order), boosters (several models, averaged),
meta (training parameters, data version, last day used for training ... record only, not used for scoring), trees (all trees' nodes flattened into a few equal-length arrays).
"""
import gzip
import hashlib
import json
from dataclasses import dataclass
from functools import cache
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.core.errors import ModelFileError

FORMAT = 1
MISSING = {"None": 0, "Zero": 1, "NaN": 2}       # LightGBM's three ways of handling missing values
ZERO = 1e-35                                      # LightGBM's threshold for "counts as 0" (kZeroThreshold)


def path(root: Path | str, version: str) -> Path:
    return Path(root) / "models" / version / "model.json.gz"


def sha256(file: Path) -> str:
    return hashlib.sha256(Path(file).read_bytes()).hexdigest()


def pack(version: str, features: list[str], dumps: list[dict], meta: dict | None = None) -> dict:
    """dumps: each LightGBM model's booster.dump_model(). Returns content that can be saved as a file.
    Only regression trees with numeric features are supported (all splits are "<="); anything else is an error, never silently computed wrong."""
    t = {k: [] for k in ("feature", "threshold", "left", "right", "default_left", "missing", "value")}
    roots = []

    def add(node: dict) -> int:
        i = len(t["feature"])
        for k in t:
            t[k].append(0)
        if "leaf_value" in node and "split_feature" not in node:
            t["feature"][i], t["value"][i] = -1, float(node["leaf_value"])
            return i
        if node.get("decision_type") != "<=":
            raise ValueError(f"Unsupported split {node.get('decision_type')!r} (only <= on numeric features is supported)")
        t["feature"][i] = int(node["split_feature"])
        t["threshold"][i] = float(node["threshold"])
        t["default_left"][i] = int(bool(node["default_left"]))
        t["missing"][i] = MISSING[node["missing_type"]]
        t["left"][i] = add(node["left_child"])
        t["right"][i] = add(node["right_child"])
        return i

    for dump in dumps:
        if len(dump["feature_names"]) != len(features):
            raise ValueError(f"The model has {len(dump['feature_names'])} features, the list has {len(features)}")
        for tree in dump["tree_info"]:
            roots.append(add(tree["tree_structure"]))
    return {"format": FORMAT, "version": version, "features": list(features), "boosters": len(dumps),
            "meta": meta or {}, "trees": {**t, "roots": roots}}


def save(root: Path | str, version: str, content: dict) -> tuple[Path, str]:
    """Write the file, return (path, sha256). If this version already has a file: same content does nothing, different content is an error (a version is written once)."""
    file = path(root, version)
    raw = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()
    data = gzip.compress(raw, mtime=0)                    # mtime=0: same content gives the same file and the same hash
    if file.exists():
        if file.read_bytes() == data:
            return file, sha256(file)
        raise FileExistsError(f"{file} already exists with different content. A version is written only once; retrain under a new version number")
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.rename(file)
    return file, sha256(file)


@dataclass(frozen=True)
class Model:
    version: str
    features: tuple[str, ...]
    boosters: int
    meta: dict
    feature: np.ndarray
    threshold: np.ndarray
    left: np.ndarray
    right: np.ndarray
    default_left: np.ndarray
    missing: np.ndarray
    value: np.ndarray
    roots: np.ndarray

    def predict(self, x: np.ndarray) -> np.ndarray:
        """x: rows = stocks, columns in the order of self.features. Returns each row's score: each model sums the leaf values of all its trees, then the models are averaged.
        Method: all trees walk together. at[i, k] is the node row i has reached in tree k; each round goes down one level until all are at leaves."""
        x = np.asarray(x, dtype="float64")
        if x.ndim != 2 or x.shape[1] != len(self.features):
            raise ValueError(f"Expected {len(self.features)} columns, got {x.shape}")
        at = np.tile(self.roots, (len(x), 1))
        rows = np.arange(len(x))[:, None]
        while True:
            f = self.feature[at]
            inner = f >= 0
            if not inner.any():
                break
            v = x[rows, np.where(inner, f, 0)]
            kind, default = self.missing[at], self.default_left[at].astype(bool)
            nan = np.isnan(v)
            v0 = np.where(nan, 0.0, v)                                         # missing compared as 0: the way "None" works
            lost = (nan & (kind == 2)) | ((nan | (np.abs(v0) <= ZERO)) & (kind == 1))
            go_left = np.where(lost, default, v0 <= self.threshold[at])
            at = np.where(inner, np.where(go_left, self.left[at], self.right[at]), at)
        return self.value[at].sum(axis=1) / self.boosters


def read(file: Path | str, expect_sha256: str | None = None) -> Model:
    file = Path(file)
    if not file.exists():
        raise ModelFileError(f"Model file not found: {file}. Train it locally (research/02_grades_short/short_train.py) or fetch it from the bucket")
    if expect_sha256 is not None:
        got = sha256(file)
        if got != expect_sha256:
            raise ModelFileError(f"Model file {file} has sha256 {got[:12]}…, the model module says {expect_sha256[:12]}…: the file was replaced")
    c = json.loads(gzip.decompress(file.read_bytes()))
    if c.get("format") != FORMAT:
        raise ModelFileError(f"Model file {file} has format {c.get('format')}; this code only reads {FORMAT}")
    t = c["trees"]
    ints = {k: np.asarray(t[k], dtype="int64") for k in ("feature", "left", "right", "default_left", "missing", "roots")}
    return Model(c["version"], tuple(c["features"]), int(c["boosters"]), c["meta"], ints["feature"],
                 np.asarray(t["threshold"], dtype="float64"), ints["left"], ints["right"], ints["default_left"],
                 ints["missing"], np.asarray(t["value"], dtype="float64"), ints["roots"])


@cache
def _load(file: str, expect_sha256: str) -> Model:
    return read(file, expect_sha256)


def load(version: str, expect_sha256: str, root: Path | str | None = None) -> Model:
    """Read this version's model file (checking sha256). Read only once per process. root defaults to the data directory in the config."""
    if root is None:
        from quantlab.core.settings import load as settings
        root = settings().data_root
    from quantlab.data.mirror import local_file  # a canonical copy exists but not locally: download it from there first
    file = local_file(root, path(root, version).relative_to(root).as_posix())
    return _load(str(file), expect_sha256)


def score(x: pd.DataFrame, version: str, features: list[str], expect_sha256: str,
          root: Path | str | None = None) -> tuple[pd.Series, dict[int, str]]:
    """The model module's score calls this. x: the features table of one rating day (row index sid, pool only). Scores every stock: the trees handle missing features themselves."""
    model = load(version, expect_sha256, root)
    if list(model.features) != list(features):
        raise ModelFileError(f"{version}: the features in the model file differ from FEATURES in the module")
    return pd.Series(model.predict(x[list(features)].to_numpy("float64")), index=x.index, dtype="float64"), {}
