"""The HTTP service. Start: uvicorn quantlab.api.app:app

    app.py       assembly: /v1, /tasks, /health, then mounts the /api and /console of internal
    auth.py      token check (/v1, /tasks)
    v1.py        /v1, where the website reads grades
    internal/    console API and pages
"""
