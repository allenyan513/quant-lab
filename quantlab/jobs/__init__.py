"""The daily pipeline: runs on a laptop (ql admin job daily) or, with the cloud extra, on the service (quantlab/cloud/tasks.py).

    daily.py     the daily pipeline: update data -> check -> features -> daily results of each live strategy. Each step is an injected function (Deps)
    steps.py     the real implementation of each step (puts the data, feature and results functions into Deps)
    watchdog.py  deadline check: every live strategy has its result file
    schedule.py  when the schedule runs, which days need a manual rerun after the data was stuck
    alerts.py    alerts: one log line in an agreed format
    runs.py      the run records (jobs/runs/<day>.json beside the data)
    rollback.py  point the data back to an old version, holding the pipeline lock
    setup.py     ql data update: the first load from FMP with the user's key (resumable stages), then catching up
"""
