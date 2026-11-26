"""The daily pipeline and cloud jobs.

    daily.py     the daily pipeline: update data -> check -> features -> grade -> publish. Each step is an injected function (Deps)
    steps.py     the real implementation of each step (puts the data, feature and grade functions into Deps)
    watchdog.py  deadline check
    alerts.py    alerts: one log line in an agreed format
    cli.py       python -m quantlab.jobs ..., ql job ...
"""
