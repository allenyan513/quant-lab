"""Training a model inside a strategy (quantlab/engine/training.py): only answers known at the time, models kept with the run."""
import json
from datetime import date

import numpy as np
import pandas as pd
import pytest
import short_signal as SS  # research/02_grades_short/ (on the path: pyproject.toml pythonpath)

from quantlab.engine.training import Label, build

FEATURES = ["roic", "momentum_12_1"]


def test_a_row_appears_only_once_its_answer_is_known(portal):
    h = 21
    rating = date(2023, 3, 1)                                   # a monthly rating day of the fake features table
    reveal = portal.session_offset(rating, h)                    # its answer needs this day's close
    at_reveal = build(portal.at(portal.session_offset(reveal, 1)), FEATURES, Label.forward_rank(h), grid="M")
    day_before = build(portal.at(reveal), FEATURES, Label.forward_rank(h), grid="M")   # 00:00 on reveal: its close not visible
    dates = lambda d: set(d.x.index.get_level_values("date").date)                     # noqa: E731
    assert rating in dates(at_reveal)
    assert rating not in dates(day_before)
    assert day_before.last < rating
    # every row's answer ends on or before the last visible close
    for d in (at_reveal, day_before):
        assert portal.session_offset(d.last, h) <= d.visible_through


def test_labels_are_the_research_dataset(store, portal):
    """Same rows and the same y as short_signal.dataset (what research's walk_forward trains on)."""
    h = 5
    ours = build(portal, FEATURES, Label.forward_rank(h), grid="D")
    first = ours.first
    theirs = SS.dataset(store, horizon=h, first=str(first), features=FEATURES).d.set_index(["date", "sid"]).sort_index()
    assert len(ours.y) > 0
    # research's dataset also labels the rating day whose close h days later is "tomorrow" (no close yet: its price is
    # carried forward from the last close); ours leaves it out, since that answer is not known yet
    extra = theirs.index.difference(ours.y.index)
    assert set(extra.get_level_values("date").date) == {portal.session_offset(ours.last, 1)}
    theirs = theirs.loc[ours.y.index]
    np.testing.assert_allclose(ours.y.to_numpy(), theirs["y"].to_numpy(), rtol=1e-6)
    np.testing.assert_allclose(ours.x.to_numpy(), theirs[FEATURES].to_numpy(), rtol=1e-6, equal_nan=True)


def test_every_keeps_one_day_in_n(portal):
    every = build(portal, FEATURES, Label.forward_return(5), grid="D", every=3, phase=1)
    whole = build(portal, FEATURES, Label.forward_return(5), grid="D")
    days, all_days = (sorted(set(d.x.index.get_level_values("date"))) for d in (every, whole))
    assert 0 < len(days) < len(all_days)
    # exactly the whole set's rows on every 3rd trading day (the 2nd of each 3) counted from the first rating day
    sessions = portal.sessions(first=all_days[0].date())
    want = {pd.Timestamp(d) for d in sessions[1::3]}
    assert set(days) == want & set(all_days)
    rows = whole.y.index[whole.y.index.get_level_values("date").isin(days)]
    assert every.y.index.equals(rows)
    assert every.y.abs().max() <= 1.0                            # forward_return is capped


def test_bad_arguments(portal):
    with pytest.raises(KeyError, match="no columns"):
        build(portal, ["no_such_feature"], Label.forward_rank(5))
    with pytest.raises(ValueError, match="horizon"):
        Label.forward_rank(0)
    with pytest.raises(ValueError, match="every"):
        build(portal, FEATURES, Label.forward_rank(5), every=2, phase=2)


STRATEGY = """
class Linear:
    def __init__(self, coef):
        self.coef = coef

    def predict(self, x):
        return np.nan_to_num(x.to_numpy(float)) @ self.coef


class Trainer(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2023, 1, 1)
        self.set_end_date(2023, 6, 30)
        spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.month_start(spy), self.time_rules.at(9, 0), self.rank)   # registered first...
        self.train(self.date_rules.month_start(spy), self.time_rules.at(9, 0), self.retrain)      # ...but training runs first

    def retrain(self):
        data = self.training_data(["roic", "momentum_12_1"], Label.forward_rank(21), grid="M")
        x = np.nan_to_num(data.x.to_numpy(float))
        coef = np.linalg.lstsq(x, data.y.to_numpy(float) - 0.5, rcond=None)[0]
        self.models.save("linear", Linear(coef), data, note="least squares")

    def rank(self):
        model = self.models.latest("linear")
        x = self.features(names=["roic", "momentum_12_1"], grid="M")
        scores = model.predict(x[["roic", "momentum_12_1"]])
        info = self.models.latest_info("linear")
        self.emit_insights([Insight.price(s, timedelta(days=30), InsightDirection.UP, magnitude=float(v), source_model=info["key"])
                            for s, v in zip(x.index, scores)])
"""


def test_a_strategy_retrains_each_month(runner):
    r, out = runner(STRATEGY, None, None)
    assert r.status == "completed", r.error
    training = out.run_json()["training"]
    assert [t["trained_on"] for t in training] == ["2023-01-03", "2023-02-01", "2023-03-01", "2023-04-03", "2023-05-01",
                                                   "2023-06-01"]
    for t in training:
        assert t["note"] == "least squares" and t["label"] == {"kind": "forward_rank", "days": 21}
        assert date.fromisoformat(t["last"]) < date.fromisoformat(t["trained_on"])
        assert (out.objects / f"{t['key']}.pkl").is_file()
        assert json.loads((out.objects / f"{t['key']}.json").read_text())["rows"] == t["rows"]
    assert training[-1]["rows"] > training[0]["rows"]               # more answers known as time goes on
    feb = json.loads((out.run_dir / "insights" / "2023-02-01.json").read_text())
    assert {i["source_model"] for i in feb["insights"]} == {"models/linear/2023-02-01"}   # scored by the model trained that morning
    assert "Model models/linear/2023-01-03 trained on" in out.log()


def test_training_is_for_backtests_only(runner):
    r, _out = runner(STRATEGY, date(2024, 12, 31), date(2024, 12, 31), live_mode=True)
    assert r.status == "failed"
    assert "only in backtests" in r.error


def test_using_a_model_before_training_says_so(runner):
    code = """
    class Early(QCAlgorithm):
        def initialize(self):
            self.set_start_date(2023, 1, 3)
            self.set_end_date(2023, 1, 3)
            self.models.latest("never")
    """
    r, _ = runner(code, None, None)
    assert r.status == "failed"
    assert "trained yet in this run" in r.error


def test_train_now(runner):
    code = """
    class Now(QCAlgorithm):
        def initialize(self):
            self.set_start_date(2023, 1, 3)
            self.set_end_date(2023, 1, 3)
            self.train(self.fit)

        def fit(self):
            self.models.save("mean", 0.5)
    """
    r, out = runner(code, None, None)
    assert r.status == "completed", r.error
    # called in initialize: it runs on the first day at 00:00, not at the moment initialize runs (the last day of data
    # when the dates come from the code), so it cannot see past the start
    assert [t["key"] for t in out.run_json()["training"]] == ["models/mean/2023-01-03"]
    assert "rows" not in out.run_json()["training"][0]


def test_runs_without_training_have_no_training_key(runner):
    code = """
    class Plain(QCAlgorithm):
        def initialize(self):
            self.set_start_date(2023, 1, 3)
            self.set_end_date(2023, 1, 3)
    """
    r, out = runner(code, None, None)
    assert r.status == "completed", r.error
    assert "training" not in out.run_json()


def test_index_names(portal):
    d = build(portal, FEATURES, Label.forward_rank(5), grid="D")
    assert d.x.index.names == ["date", "sid"] and isinstance(d.x.index.get_level_values("date"), pd.DatetimeIndex)


def test_in_sample_against_out_of_sample(runner, store):
    from quantlab.research.evaluate import TRAINING_FILE, evaluate_training

    project = runner.project(STRATEGY)
    r, out = runner.run(project, None, None)
    assert r.status == "completed", r.error
    res = evaluate_training(out.run_dir, store, min_names=10, project=project)
    models = res["models"]
    assert [m["trained_on"] for m in models] == [t["trained_on"] for t in out.run_json()["training"]]
    for m in models:
        assert m["note"] is None
        assert m["in_sample_days"] > 0 and m["out_of_sample_days"] == 1      # monthly grid: one rating day per model
        assert isinstance(m["in_sample"], float) and isinstance(m["out_of_sample"], float)
    assert res["out_of_sample"]["days"] == len(models)
    assert json.loads((out.run_dir / TRAINING_FILE).read_text())["models"][0]["key"] == "models/linear/2023-01-03"
    # without the model file (another laptop), out-of-sample is still measured
    (out.objects / "models" / "linear" / "2023-01-03.pkl").unlink()
    again = evaluate_training(out.run_dir, store, min_names=10, project=project)["models"][0]
    assert again["in_sample"] is None and "stay on the laptop" in again["note"] and again["out_of_sample"] is not None


def test_ql_backtest_prints_the_comparison(store, runner, settings):
    from quantlab.engine.backtest import run_and_record

    said = []
    project = runner.project(STRATEGY)
    result, code = run_and_record(settings, project, store=store, start=None, end=None, register=False,
                                  run_dir=runner.tmp / "runs" / "rr", objects_dir=runner.tmp / "objects" / "rr", report=said.append)
    assert code == 0, result.error
    assert said[0].startswith("Trained models: in sample")
    assert any("2023-02-01  learned" in s for s in said)
    assert said[-1].startswith("  all days out of sample:")


def test_a_frozen_model_that_saw_the_backtest_years_is_flagged(runner, fake_models):
    code = """
    class Uses(QCAlgorithm):
        def initialize(self):
            self.set_start_date(2024, 12, 27)
            self.set_end_date(2024, 12, 31)
            self.model("t1")
    """
    fake_models.TRAINED_THROUGH = date(2024, 12, 30)
    r, out = runner(code, None, None)
    assert r.status == "completed", r.error
    assert r.statistics["In-Sample Model"] == "t1 through 2024-12-30"
    assert "its scores up to 2024-12-30 are in sample" in out.log()
    fake_models.TRAINED_THROUGH = date(2024, 12, 26)                        # trained before the start: nothing to say
    r, out = runner(code, None, None)
    assert "In-Sample Model" not in r.statistics


@pytest.mark.laptop                                                     # lightgbm
def test_reference_strategy_short_7d_wf(runner, store):
    r, out = runner.run("short_7d_wf", date(2024, 12, 2), date(2024, 12, 31), tag="wf")
    assert r.status == "completed", r.error
    training = out.run_json()["training"]
    assert [t["trained_on"] for t in training] == ["2024-12-02"]         # starts in December: trained on its first day
    assert training[0]["label"] == {"kind": "forward_rank", "days": 7} and training[0]["every"] == 5
    day = json.loads((out.run_dir / "insights" / "2024-12-10.json").read_text())
    assert day["insights"] and {i["source_model"] for i in day["insights"]} == {"models/lgbm/2024-12-02"}
