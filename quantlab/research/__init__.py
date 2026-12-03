"""Research: the ruler, the evaluator, the table-reading interface, the experiment registry.

        panel.py        panel and answers (load_panel). One of the few places in the platform allowed to "look at the future": the answers need prices after the rating date
        grading.py      the ruler: grading, main metric, pass rule, random baseline, evaluation.json
        short.py        extra rules for the short-term grades (old 3-month definition)
        short_signal.py the short-term trading signal: dataset from the features table, rolling training
        short_train.py  trains short_v1 into the official model file
        daily.py        horizons in trading days (3, 7, 14)
        events.py       event studies (earnings, rating changes)
        tech.py         indicators of the short-signal prototype
        ff.py           Fama-French factors (research and evaluation only)
        lab/            ablation tool (ql admin lab ablate)
        evaluate.py     evaluator: the ratings of one backtest -> evaluation.json
        read.py         table-reading interface for notebooks
        experiments.py  experiment registry (experiments table, runs/<run_id>/)
        plots.py        charts (needs matplotlib, only used in the research environment)
    cli.py          ql study …

Reads that look at the future always use DataPortal(store, as_of=None). Features, models and algorithms must not read
this way.
"""
