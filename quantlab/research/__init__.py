"""Research: the ruler, the evaluator, the table-reading interface, the experiment registry.

        panel.py        panel and answers (load_panel). One of the few places in the platform allowed to "look at the future": the answers need prices after the rating date
        grading.py      the ruler: grading, main metric, pass rule, random baseline, evaluation.json
        short.py        extra rules for the short-term grades
        evaluate.py     evaluator: the ratings of one backtest -> evaluation.json
        read.py         table-reading interface for notebooks
        experiments.py  experiment registry (experiments table, runs/<run_id>/)
        plots.py        charts (needs matplotlib, only used in the research environment)
    cli.py          ql study …

Reads that look at the future always use DataPortal(store, as_of=None). Features, models and algorithms must not read
this way.
"""
