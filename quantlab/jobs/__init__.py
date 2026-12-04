"""The daily pipeline and cloud jobs.

    daily.py     the daily pipeline: update data -> check -> features -> daily results of each live strategy. Each step is an injected function (Deps)
    steps.py     the real implementation of each step (puts the data, feature and results functions into Deps)
    watchdog.py  deadline check: every live strategy has its result file
    schedule.py  when the schedule runs, which days need a manual rerun after the data was stuck
    alerts.py    alerts: one log line in an agreed format
    cli.py       python -m quantlab.jobs ..., ql admin job ...
"""
