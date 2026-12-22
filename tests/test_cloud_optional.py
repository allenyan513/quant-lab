"""The cloud part is optional (2026-12-14): quantlab/cloud/ holds everything that needs the cloud extra (google-cloud-storage),
and the rest of QuantLab works without it. Checked from the code (no other module imports it or quantlab.cloud, except the one
lazy import that turns a gs:// address into a bucket) and by running the command line with it hidden.

fastapi and uvicorn are base dependencies since 2026-12-21 (a node's read-only API, quantlab/live/api.py; the data node's,
quantlab/live/data_api.py). They stay in the cloud service and those two files, and the command line does not load them to start."""
import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CLOUD_PACKAGES = {"google"}
WEB_PACKAGES = {"fastapi", "uvicorn", "starlette"}
MAY_SERVE_HTTP = {"quantlab/live/api.py", "quantlab/live/data_api.py"}          # besides quantlab/cloud/: a live node's API, the data node's
# the only place outside quantlab/cloud/ that may import it: sync.remote_of, lazily, for a gs:// master copy
MAY_IMPORT_CLOUD = {"quantlab/data/sync.py"}


def _imports(path: Path) -> list[tuple[int, str]]:
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out += [(node.lineno, a.name) for a in node.names]
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            out.append((node.lineno, node.module))
    return out


def test_only_quantlab_cloud_uses_the_cloud_packages():
    bad = []
    for p in sorted((ROOT / "quantlab").rglob("*.py")):
        rel = p.relative_to(ROOT).as_posix()
        if rel.startswith("quantlab/cloud/"):
            continue
        for line, name in _imports(p):
            if name.split(".")[0] in CLOUD_PACKAGES:
                bad.append(f"{rel}:{line} imports {name}")
            if name.split(".")[0] in WEB_PACKAGES and rel not in MAY_SERVE_HTTP:
                bad.append(f"{rel}:{line} imports {name}")
            if (name == "quantlab.cloud" or name.startswith("quantlab.cloud.")) and rel not in MAY_IMPORT_CLOUD:
                bad.append(f"{rel}:{line} imports {name}")
    assert not bad, ("the cloud extra is optional: only quantlab/cloud/ may use google-cloud-storage, only it and "
                     f"quantlab/live/api.py and data_api.py serve HTTP, and the rest of QuantLab does not import quantlab.cloud: {bad}")


HIDE = """
import sys
class Hide:
    def find_spec(self, name, path=None, target=None):
        if name.split(".")[0] in {"google", "fastapi", "uvicorn", "starlette"}:
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
sys.meta_path.insert(0, Hide())
from quantlab.cli import build_parser
from quantlab.core.errors import QuantLabError
from quantlab.data import sync
build_parser()
try:
    sync.remote_of("gs://some-bucket")
except QuantLabError as e:
    print("refused:", e, "|", e.fix)
"""


def test_the_command_line_works_without_the_cloud_extra():
    """Also hides fastapi and uvicorn: the command line starts without loading them (only a node that serves its API does)."""
    out = subprocess.run([sys.executable, "-c", HIDE], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    assert "refused:" in out and "cloud extra" in out and "uv sync --extra cloud" in out
