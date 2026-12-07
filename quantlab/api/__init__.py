"""The HTTP service. Start: uvicorn quantlab.api.app:app

    app.py       assembly: /tasks, /files, /health
    auth.py      token check (/tasks, /files)
    files.py     /files, the read-only data entry point (also where the daily results are read from outside)

The website, its dashboard API (internal/) and sign-in (identity.py) were removed on 2026-12-07: git tag web-last has them.
"""
