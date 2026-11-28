"""The HTTP service. Start: uvicorn quantlab.api.app:app

    app.py       assembly: /tasks, /files, /health, then mounts internal: /api, the public site and /dashboard
    auth.py      token check (/tasks, /files)
    files.py     /files, the read-only data entry point (also where the daily results are read from outside)
    internal/    console API and pages
"""
