"""Run in a fresh interpreter by test_modules.py (other tests have already imported pandas & co, so the check needs its own process).

    python -m web.probe_modules (cwd tests/) startup <data root>
        build the real service (create_app) and call /health: print {"modules": n, "heavy": [...]}
    python -m web.probe_modules (cwd tests/) api <data root> <database url> <last day> <endpoints json>
        mount the console API like tests/web/conftest.py does and call each endpoint once, in the order given:
        print {name: {"status": code, "heavy": [heavy packages this request loaded for the first time]}}
"""
import json
import sys

HEAVY = ("pandas", "numpy", "pyarrow", "duckdb", "exchange_calendars", "jwt", "cryptography", "scipy", "statsmodels")


def loaded() -> set[str]:
    return {h for h in HEAVY if h in sys.modules}


def startup(root: str) -> dict:
    from pathlib import Path

    from fastapi.testclient import TestClient

    from quantlab.api.app import create_app
    from quantlab.core.settings import Settings
    app = create_app(Settings(data_root=Path(root), database_url="postgresql:///unused"), connect=lambda: None)
    assert TestClient(app).get("/health").json() == {"ok": True}
    return {"modules": len(sys.modules), "heavy": sorted(loaded())}


def api(root: str, url: str, last_day: str, endpoints: dict) -> dict:
    from datetime import date
    from functools import partial
    from pathlib import Path

    from quantlab.core import db
    from quantlab.core.settings import Settings
    from quantlab.data.store import Store
    from web.conftest import World
    w = World(Path(root), url, Store(Path(root)), date.fromisoformat(last_day), partial(db.connect, url),
              Settings(data_root=Path(root), database_url=url, code_version="test"), Path(root).parent / "strategies")
    client = w.client()
    out = {}
    for name, path in endpoints.items():
        before = loaded()
        status = client.get(path).status_code
        out[name] = {"status": status, "heavy": sorted(loaded() - before)}
    return out


if __name__ == "__main__":
    what, *args = sys.argv[1:]
    if what == "startup":
        print(json.dumps(startup(*args)))
    else:
        print(json.dumps(api(*args[:3], json.loads(args[3]))))
