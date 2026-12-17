"""The optional cloud part of QuantLab (2026-12-14): install it with `uv sync --extra cloud` (google-cloud-storage, fastapi, uvicorn).
Nothing else in QuantLab needs it; tests/test_cloud_optional.py keeps it that way.

    gcs.py     a Google Cloud Storage bucket as the master copy of the data (QUANTLAB_DATA_ORIGIN=gs://...), reached through
               quantlab.data.sync.remote_of
    app.py     the HTTP service (uvicorn quantlab.cloud.app:app): /tasks, /files, /health
    tasks.py   /tasks/...: the daily pipeline, the deadline check and rollback, on a schedule from Cloud Scheduler
    start.py   /tasks/daily/start: starts the pipeline in a second request and returns at once
    files.py   /files/...: the daily result files (results/), read-only, for other projects to fetch
    auth.py    the tokens
"""
