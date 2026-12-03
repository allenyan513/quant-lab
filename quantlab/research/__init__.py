"""Research: the ruler, the evaluator, the table-reading interface, the experiment registry. Tools for any strategy, no product's own code:
a product's research code lives with its notebooks (the 7-day signal's dataset, rolling training and model training are in
research/02_grades_short/, since 2026-12-03).

        panel.py        panel and answers (load_panel). One of the few places in the platform allowed to "look at the future": the answers need prices after the rating date
        grading.py      the ruler: grading, main metric, pass rule, random baseline, evaluation.json
        short.py        extra rules for the short-term grades (old 3-month definition; the ablation tool lab/ still applies them)
        daily.py        horizons in trading days (3, 7, 14)
        events.py       event studies (earnings, rating changes)
        ff.py           Fama-French factors (research and evaluation only)
        lab/            ablation tool (ql admin lab ablate)
        evaluate.py     evaluator: the ratings of one backtest -> evaluation.json
        read.py         table-reading interface for notebooks
        experiments.py  experiment registry (experiments table, runs/<run_id>/)
        plots.py        charts (needs matplotlib, only used in the research environment)
    The command line (ql study …) is quantlab/cli/research.py.

Reads that look at the future always use DataPortal(store, as_of=None). Features, models and algorithms must not read
this way.
"""
