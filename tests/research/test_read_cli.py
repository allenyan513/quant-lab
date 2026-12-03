"""Table-reading interface, ql study, charts."""
import json
import re

import pandas as pd
import pytest

from quantlab.cli import build_parser
from quantlab.core.errors import NotVisible
from quantlab.core.settings import Settings
from quantlab.research import read as R


def test_read(store):
    f = R.read("features", columns=["sid", "date", "roic"], first="2024-01-01", last="2024-03-31", store=store)
    assert list(f.columns) == ["sid", "date", "roic"]
    assert f["date"].min() >= pd.Timestamp(2024, 1, 1) and f["date"].max() <= pd.Timestamp(2024, 3, 31)
    old_style = R.read(object(), "features", columns=["sid", "date"], first="2024-01-01", last="2024-03-31",
                       store=store)                              # old notebook's read(qb, table name, ...)
    pd.testing.assert_frame_equal(old_style, f[["sid", "date"]])
    sec = R.read("securities", store=store)
    assert len(sec) == 84
    q = R.read("statements", where="freq = ?", params=["A"], first="2022-01-01", store=store)
    assert (q["freq"] == "A").all() and q["period_end"].min() >= pd.Timestamp(2022, 1, 1)
    with pytest.raises(NotVisible):
        R.read("delistings", store=store)
    with pytest.raises(KeyError):
        R.read("nope", store=store)
    with pytest.raises(ValueError):
        R.read("securities", first="2020-01-01", store=store)


def _run(argv, root, url=None):
    args = build_parser().parse_args(argv)
    return args.func(args, Settings(data_root=root, database_url=url, code_version="test"))


def test_ql_study(fresh_store, capsys):
    root = fresh_store.root
    assert _run(["admin", "study", "feature", "roic"], root) == 0
    out = capsys.readouterr().out
    assert "Main metric" in out and "Passes" in out
    assert _run(["admin", "study", "feature", "not_a_feature"], root) == 1     # that column is not in the features table
    assert "ql admin features build" in capsys.readouterr().err
    assert _run(["admin", "study", "baseline", "--draws", "30"], root) == 0
    assert "95% range" in capsys.readouterr().out
    assert _run(["admin", "study", "list"], root) == 0
    out = capsys.readouterr().out
    assert "single_feature" in out and "baseline" in out
    runs = sorted((root / "runs").iterdir())
    ev = [json.loads((r / "evaluation.json").read_text()) for r in runs if (r / "evaluation.json").exists()
          and json.loads((r / "run.json").read_text()).get("kind") == "study"]
    assert len(ev) == 1 and ev[0]["horizon"] == 12


def test_ql_study_with_database(fresh_store, pg, capsys):
    assert _run(["admin", "study", "feature", "roic", "--horizon", "1"], fresh_store.root, pg) == 0
    assert "parameter set #1" in capsys.readouterr().out
    assert _run(["admin", "study", "list", "--name", "single_feature"], fresh_store.root, pg) == 0
    assert '"horizon": 1' in capsys.readouterr().out


@pytest.mark.laptop                                  # matplotlib
def test_plots(store):
    import matplotlib
    matplotlib.use("Agg")
    from quantlab.research import grading as G
    from quantlab.research import plots as P
    from quantlab.research.panel import load_panel
    d = load_panel(store)
    ev = G.evaluate(d, d["roic"])
    r, _ = G.summarise(ev)
    rand, grades = G.random_grading(d, draws=20)
    curve = pd.DataFrame({"factor": ["roic", "roic"], "horizon": [1, 12], "main": [1.0, 2.0], "main_t": [1.5, 2.5],
                          "passed": [False, True]})
    figs = [P.plot_base_rate(ev["base"]), P.plot_random(rand, grades), P.plot_models({"roic": r}, r["base"]),
            P.plot_yearly_main({"roic": ev}), P.plot_decay(curve, noise={1: (-1, 1), 12: (-2, 2)})]
    ev2 = G.evaluate(d, d["earnings_yield"])
    r2, _ = G.summarise(ev2)
    table = pd.DataFrame({("Full period", "Beat %"): [r[g] for g in "SABCD"], ("Full period", "Excess %"): [0.5, -0.0, 1, 2, 3]},
                         index=list("SABCD"))
    share = pd.DataFrame({"Banks": [20.0, 25.0], "Tech": [10.0, 5.0]}, index=[2020, 2021])
    figs += [P.plot_models({"roic": r, "earnings_yield": r2}, r["base"]),
             P.plot_yearly_main({"roic": ev, "earnings_yield": ev2}),
             P.plot_forest({"roic": r, "earnings_yield": r2}, noise=(-0.4, 0.4)),
             P.plot_grade_returns(table), P.plot_tilt(share, share * 0 + 10),
             P.plot_lines({"S grade": share["Banks"], "Universe": share["Tech"]}, title="t", ylabel="%")]
    assert all(len(f.axes) >= 1 for f in figs)
    texts = [t.get_text() for f in figs for ax in f.axes for t in ax.texts]
    assert not [t for t in texts if re.fullmatch(r"[−-]0(\.0+)?", t.strip())]      # "-0.0" does not appear
    import matplotlib.pyplot as plt
    plt.close("all")


@pytest.mark.laptop                                  # matplotlib
def test_plot_fonts_survive_after_context(store, recwarn):
    """A notebook draws after the rc_context has exited: the CJK font must still be there then and must not fall back to
    the default font (CJK once turned into boxes)."""
    import io
    import warnings

    import matplotlib
    matplotlib.use("Agg")
    from quantlab.research import plots as P
    if len(P.FONTS) == 1:
        pytest.skip("No CJK font on this machine")
    base = pd.Series([40.0, 45.0], index=pd.to_datetime(["2020-01-02", "2020-02-03"]))
    fig = P.plot_base_rate(base)
    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        fig.savefig(io.BytesIO(), format="png")                 # draw outside the rc_context
    assert not [x for x in w if "missing from font" in str(x.message)]
    import matplotlib.pyplot as plt
    plt.close("all")


def test_ql_study_model(fresh_store, capsys):
    """ql admin study model: the model's score equals "call score on each rating date directly", registered as long_model."""
    from quantlab import models
    from quantlab.research import grading as G
    from quantlab.research.panel import load_panel, model_scores
    root = fresh_store.root
    assert _run(["admin", "study", "model", "v5"], root) == 0
    assert "Model v5" in capsys.readouterr().out
    assert _run(["admin", "study", "model", "v9"], root) == 1
    run = [r for r in sorted((root / "runs").iterdir()) if json.loads((r / "run.json").read_text()).get("name") == "long_model"]
    assert len(run) == 1
    got = json.loads((run[0] / "evaluation.json").read_text())["summary"]
    d = load_panel(fresh_store)
    on = d["date"].iloc[-1]
    day = d[d["date"] == on]
    want = models.get("v5").score(day.set_index("sid"))[0]
    pd.testing.assert_series_equal(model_scores(d, "v5")[day.index].set_axis(day["sid"]), want, check_names=False)
    assert got["main"] == pytest.approx(G.summarise(G.evaluate(d, model_scores(d, "v5")))[0]["main"], abs=0.006)   # JSON keeps two decimals
