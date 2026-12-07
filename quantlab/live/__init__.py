"""Running strategies forward, every trading day (2026-12-03). 

    outputs.enabled       outputs.py   one result file a day: which stocks the strategy likes, read by third parties (config.json)
    ql paper start <name> paper.py     a paper account on this laptop, moved forward each trading day on simulated money (node.py)
    live_trade.enabled    (not yet)    real trading (config.json)

The engine (quantlab/engine/) only computes: a live day, the paper broker's fills. This package decides which strategies run which day,
writes what they produce to the data directory and the bucket, once and never changed, and keeps the indexes and accounts.
The daily pipeline (quantlab/jobs/steps.py), the console API and the command line call it.
"""
