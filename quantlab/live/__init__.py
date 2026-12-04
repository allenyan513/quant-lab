"""Running strategies forward, every trading day (2026-12-03). A strategy's config.json has one switch per way the platform runs it:

    outputs.enabled       outputs.py   one result file a day: which stocks the strategy likes, read by third parties
    paper_trade.enabled   paper.py     a paper account replayed every night on simulated money
    live_trade.enabled    (not yet)    real trading

The engine (quantlab/engine/) only computes: a live day, the paper broker's fills. This package decides which strategies run which day,
writes what they produce to the data directory and the bucket, once and never changed, and keeps the indexes and accounts.
The daily pipeline (quantlab/jobs/steps.py), the console API and the command line call it.
"""
