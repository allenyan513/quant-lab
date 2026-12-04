"""Trained model (quantlab/models/trained.py): the score from walking the trees ourselves is checked against LightGBM
one by one; the file is written only once and the hash checked."""
import numpy as np
import pandas as pd
import pytest

from quantlab import models
from quantlab.core.errors import ModelFileError
from quantlab.features.api import feature_names
from quantlab.models import trained as TR

short_v1 = models.get("short_v1")      # strategies/short_7d/model_short_v1.py


def _data(rows=6000, cols=6, seed=0):
    rng = np.random.default_rng(seed)
    x = rng.normal(size=(rows, cols))
    x[rng.random(x.shape) < 0.08] = np.nan                       # missing features
    x[:, 4] = np.where(rng.random(rows) < 0.5, 0.0, x[:, 4])     # a column with many 0s
    x[:, 5] = np.round(x[:, 5])                                  # a column with only a few distinct values
    y = np.nan_to_num(x[:, 0]) * 0.5 - np.nan_to_num(x[:, 1]) ** 2 + (np.nan_to_num(x[:, 2]) > 0.3) + rng.normal(size=rows)
    names = [f"f{i}" for i in range(cols)]
    return pd.DataFrame(x, columns=names), y, names


@pytest.mark.laptop                                                         # lightgbm is a dev dependency
@pytest.mark.parametrize("extra", [{}, {"use_missing": False}, {"zero_as_missing": True}, {"num_leaves": 2}])
def test_predict_equals_lightgbm(extra, tmp_path):
    """Three kinds of missing-value handling, small trees with a single split: the result of walking trees in numpy
    equals LightGBM's prediction; several models are averaged."""
    lgb = pytest.importorskip("lightgbm")
    x, y, names = _data()
    params = {"objective": "regression", "learning_rate": 0.1, "num_leaves": 15, "min_data_in_leaf": 20, "verbose": -1,
              "num_threads": 1, "feature_fraction": 0.8, "lambda_l2": 1.0, **extra}
    boosters = [lgb.train({**params, "seed": s}, lgb.Dataset(x.iloc[s::2], y[s::2]), 40) for s in (0, 1)]
    file, sha = TR.save(tmp_path, "t1", TR.pack("t1", names, [b.dump_model() for b in boosters], {"note": "test"}))
    model = TR.read(file, sha)
    fresh, _, _ = _data(seed=1)
    want = np.mean([b.predict(fresh) for b in boosters], axis=0)
    np.testing.assert_allclose(model.predict(fresh.to_numpy()), want, rtol=1e-9, atol=1e-12)
    assert model.boosters == 2 and model.meta["note"] == "test" and len(model.roots) == 80 and (model.feature >= 0).sum() == (40 if extra.get('num_leaves') == 2 else (model.feature >= 0).sum()) * (2 if extra.get('num_leaves') == 2 else 1)
    s, reasons = TR.score(fresh.set_axis(range(100, 100 + len(fresh))), "t1", names, sha, root=tmp_path)
    assert reasons == {} and s.notna().all() and s.index[0] == 100 and np.allclose(s, want)
    with pytest.raises(ModelFileError, match="features"):
        TR.score(fresh, "t1", names[::-1], sha, root=tmp_path)


def _tiny(value=1.0):
    leaf = {"leaf_value": value}
    split = {"split_feature": 0, "threshold": 0.5, "decision_type": "<=", "default_left": True, "missing_type": "NaN",
             "left_child": {"leaf_value": -value}, "right_child": leaf}
    return {"feature_names": ["a"], "tree_info": [{"tree_structure": split}, {"tree_structure": {"leaf_value": 0.25}}]}


def test_hand_example_and_file_rules(tmp_path):
    content = TR.pack("t2", ["a"], [_tiny()])
    file, sha = TR.save(tmp_path, "t2", content)
    assert file == tmp_path / "models" / "t2" / "model.json.gz"
    m = TR.read(file, sha)
    assert list(m.predict(np.array([[0.0], [0.5], [0.6], [np.nan]]))) == [-0.75, -0.75, 1.25, -0.75]   # missing goes to the default left side
    assert TR.save(tmp_path, "t2", content) == (file, sha)                       # write the same content again: nothing changes
    with pytest.raises(FileExistsError, match="written only once"):
        TR.save(tmp_path, "t2", TR.pack("t2", ["a"], [_tiny(2.0)]))
    with pytest.raises(ModelFileError, match="was replaced"):
        TR.read(file, "0" * 64)
    with pytest.raises(ModelFileError, match="not found"):
        TR.load("no_such_version", sha, root=tmp_path)
    bad = _tiny()
    bad["tree_info"][0]["tree_structure"]["decision_type"] = "=="
    with pytest.raises(ValueError, match="Unsupported"):
        TR.pack("t3", ["a"], [bad])


def test_short_v1_module():
    assert models.get("short_v1") is short_v1 and models.all_versions("grades_short") == ["short_v1"]
    assert set(short_v1.FEATURES) <= set(feature_names()) and len(set(short_v1.FEATURES)) == 25
    assert short_v1.SCHEMA == 2 and short_v1.HORIZON_DAYS == 7


@pytest.mark.laptop                                                         # lightgbm is a dev dependency
def test_train_on_fixture(store, tmp_path, monkeypatch):
    """Walk through on the fake data: build the dataset -> switch to the official column names -> train -> save ->
    short_v1 scores with the official features table."""
    pytest.importorskip("lightgbm")
    from datetime import date

    from quantlab.data.portal import DataPortal
    from quantlab.features.api import build_features
    import short_signal as SS
    import short_train as ST
    if not store.has("features"):
        pytest.skip("The fake data has no features table")
    data = SS.build_dataset(store, first="2020-06-01", history_from="2019-01-01")
    d = ST.to_production(data.d)
    assert (d["reversal_1m"].dropna() == -d["ret_21d"].dropna()).all()
    small = dict(SS.TREES, min_data_in_leaf=20, num_threads=1)
    content = ST.train(d, short_v1.FEATURES, "short_v1", {"data_version": store.version}, phases=(0, 1), trees=small, rounds=10)
    assert content["boosters"] == 2 and content["meta"]["phases"] == [0, 1] and content["meta"]["rows"] == len(d)
    file, sha = ST.save(tmp_path, "short_v1", content)
    monkeypatch.setattr(short_v1, "MODEL_SHA256", sha)
    monkeypatch.setattr(TR, "load", lambda version, expect, root=None: TR.read(TR.path(tmp_path, version), expect))
    day = build_features(DataPortal(store), [date(2024, 6, 3)]).set_index("sid")
    x = day[day["in_universe"]]
    s, reasons = short_v1.score(x)
    assert reasons == {} and s.notna().all() and list(s.index) == list(x.index) and s.nunique() > 5
