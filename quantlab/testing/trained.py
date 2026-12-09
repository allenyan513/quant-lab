"""A fake trained model for tests: short_v1 reads a tiny tree file instead of the real one (which only the bucket has), so
the same fake data gives the same results on every machine.

    fake_trained_models(root)   context manager: short_v1 reads a fake tree file written under root
"""
from contextlib import contextmanager

from quantlab import models


def _split(feature: int, threshold: float, low: float, high: float) -> dict:
    return {"tree_structure": {"split_feature": feature, "threshold": threshold, "decision_type": "<=", "default_left": True,
                               "missing_type": "NaN", "left_child": {"leaf_value": low}, "right_child": {"leaf_value": high}}}


@contextmanager
def fake_trained_models(root):
    """short_v1 scores with trees from <data dir>/models/short_v1/model.json.gz: the real file is in the bucket (and maybe on
    a laptop), never in fake data. Inside this block it reads a tiny file of the same format written to root instead
    (two trees: short-term return and ROIC, so scores differ between stocks), with MODEL_SHA256 set to that file's hash.
    Everything is put back on exit. Tests and local fake data must never depend on the real file."""
    from quantlab.models import trained as _trained  # lazy: loads pandas
    short_v1 = models.get("short_v1")
    f = short_v1.FEATURES
    dump = {"feature_names": list(f), "tree_info": [_split(f.index("ret_5d"), 0.0, -0.2, 0.3),
                                                    _split(f.index("roic"), 0.1, -0.1, 0.15)]}
    _, sha = _trained.save(root, short_v1.VERSION, _trained.pack(short_v1.VERSION, f, [dump], {"note": "fake, for tests"}))
    real_sha, real_load = short_v1.MODEL_SHA256, _trained.load

    def load(version, expect_sha256, root_=None):
        return _trained.read(_trained.path(root, version), expect_sha256)

    short_v1.MODEL_SHA256, _trained.load = sha, load
    try:
        yield sha
    finally:
        short_v1.MODEL_SHA256, _trained.load = real_sha, real_load
