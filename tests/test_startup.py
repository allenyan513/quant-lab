"""What starting the service loads: a cold Cloud Run start must not wait for the data libraries (2026-11-27)."""
import subprocess
import sys


def test_starting_the_service_loads_no_data_libraries(tmp_path):
    """/health, /files and /tasks must answer a cold Cloud Run start without pandas & co (4.4 s of import there on 11-27): the console API
    that needs them is built on its first request (quantlab/api/app.py, BuiltOnFirstRequest). In a fresh interpreter, since other tests import them."""
    code = f"""
import sys
from pathlib import Path
from fastapi.testclient import TestClient
from quantlab.api.app import create_app
from quantlab.core.settings import Settings
app = create_app(Settings(data_root=Path({str(tmp_path)!r}), database_url="postgresql:///unused"), connect=lambda: None)
c = TestClient(app)
assert c.get("/health").json() == {{"ok": True}}
heavy = {{"pandas", "numpy", "pyarrow", "duckdb", "exchange_calendars", "jwt"}}
print(sorted(heavy & set(sys.modules)))
c.get("/console")                       # the console page itself needs none either
print(sorted(heavy & set(sys.modules)))
"""
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True).stdout.split("\n")
    assert out[0] == "[]", f"loaded at startup: {out[0]}"
    assert out[1] == "[]", f"loaded by the console page: {out[1]}"
