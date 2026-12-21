"""Engine test tools: write a piece of strategy code into a strategy folder and run it; fake model; reading run products.

All use fake data (the store in tests/conftest.py, read-only). The run directory and object_store always go in tmp_path,
nothing is written to the shared fake data directory.
"""
import json
import sys
import textwrap
import types
from datetime import date
from pathlib import Path

import pandas as pd
import pytest
from test_timeline import truncate

from quantlab.engine.api import run_algorithm

HEADER = "from quantlab.strategy import *\n"


def write_project(root: Path, name: str, code: str, files: dict[str, str] | None = None,
                  params: dict | None = None) -> Path:
    d = root / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.py").write_text(HEADER + textwrap.dedent(code), encoding="utf-8")
    for fname, text in (files or {}).items():
        (d / fname).write_text(textwrap.dedent(text), encoding="utf-8")
    if params is not None:
        (d / "config.json").write_text(json.dumps({"parameters": params}), encoding="utf-8")
    return d


class Runner:
    """runner(code, start, end, **kw): write a strategy, run it once, return (RunResult, helper to read the products)."""

    def __init__(self, store, tmp_path: Path):
        self.store, self.tmp = store, tmp_path
        self.n = 0

    def project(self, code: str, files=None, params=None, name=None) -> Path:
        self.n += 1
        return write_project(self.tmp / "projects", name or f"algo{self.n}", code, files, params)

    def run(self, project, start: date | None, end: date | None, *, store=None, params=None, live_mode=False,
            objects_dir=None, tag=None):
        tag = tag or f"run{self.n}-{'live' if live_mode else 'bt'}-{start}"
        run_dir = self.tmp / "runs" / tag
        objects_dir = objects_dir or self.tmp / "objects" / Path(str(project)).name
        r = run_algorithm(project, store=store or self.store, start=start, end=end, params=params,
                          live_mode=live_mode, run_dir=run_dir, objects_dir=objects_dir, run_id=tag)
        return r, Output(r.run_dir, objects_dir, live_mode)

    def __call__(self, code, start, end, **kw):
        files = kw.pop("files", None)
        return self.run(self.project(code, files=files), start, end, **kw)


class Output:
    def __init__(self, run_dir: Path, objects_dir: Path, live: bool):
        self.run_dir, self.objects_dir = Path(run_dir), Path(objects_dir)
        self.objects = self.objects_dir if live else self.run_dir / "objects"

    def json(self, key: str):
        return json.loads((self.objects / key).read_text(encoding="utf-8"))

    def log(self) -> str:
        return (self.run_dir / "log.txt").read_text(encoding="utf-8")

    def run_json(self) -> dict:
        return json.loads((self.run_dir / "run.json").read_text(encoding="utf-8"))


@pytest.fixture(scope="session")
def cut(store, tmp_path_factory):
    """cut(day): the fake data as it was at day's close, made once per day for the whole test run."""
    root, made = tmp_path_factory.mktemp("cut"), {}

    def at(day: date):
        if day not in made:
            made[day] = truncate(store, root / str(day), day)
        return made[day]
    return at


@pytest.fixture
def runner(store, tmp_path) -> Runner:
    return Runner(store, tmp_path)


def _fake_score(x: pd.DataFrame):
    s = x["roic"].astype("float64").rename("score")
    return s, {sid: "missing_data" for sid in s.index[s.isna()]}


@pytest.fixture
def fake_models(monkeypatch):
    """Inject a fake quantlab.models into sys.modules: only one model, t1, which sorts by roic."""
    t1 = types.ModuleType("fake_model_t1")
    t1.VERSION, t1.PRODUCT, t1.SCHEMA, t1.UNIVERSE = "t1", "grades", 2, "us_top3000_adv1m"
    t1.FEATURES, t1.DESCRIPTION, t1.score = ["roic"], "test only: sorted by roic", _fake_score
    mod = types.ModuleType("quantlab.models")

    def get(version):
        if version != "t1":
            raise KeyError(version)
        return t1
    mod.get, mod.all_versions = get, lambda product=None: ["t1"]
    monkeypatch.setitem(sys.modules, "quantlab.models", mod)
    return t1
