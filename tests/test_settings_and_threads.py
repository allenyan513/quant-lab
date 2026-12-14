"""Settings and threads (#332 item 54), checked from the code.

- Settings are read in one place, quantlab/core/settings.py (CLAUDE.md "Settings"): `.env` < `~/.config/quantlab/prod.env` (when asked) < environment. A stray
  os.environ elsewhere skips that order and the docs (#147, #209).
- The service answers requests on several threads. Something built lazily and shared (a pool, a client, a connection) must be
  built under a lock, or concurrent first requests each build one: #277 opened a database pool (since removed) per concurrent first request."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SETTINGS = "quantlab/core/settings.py"
# Code the service runs on request threads, where shared things are built lazily.
SHARED = ("quantlab/api", "quantlab/core", "quantlab/data")


def _py(*folders: str) -> list[Path]:
    return [p for f in folders for p in sorted((ROOT / f).rglob("*.py"))]


def _rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def env_reads(path: Path) -> list[int]:
    """Lines that read the environment: os.environ, os.getenv, os.putenv, or importing environ / getenv from os."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Attribute) and node.attr in {"environ", "getenv", "putenv", "environb"} \
                and isinstance(node.value, ast.Name) and node.value.id == "os":
            out.append(node.lineno)
        elif isinstance(node, ast.ImportFrom) and node.module == "os" \
                and any(a.name in {"environ", "getenv", "environb"} for a in node.names):
            out.append(node.lineno)
    return sorted(set(out))


def _target(e: ast.expr) -> str | None:
    if isinstance(e, ast.Name):
        return e.id
    if isinstance(e, ast.Attribute) and isinstance(e.value, ast.Name) and e.value.id == "self":
        return f"self.{e.attr}"
    return None


def unlocked_lazy_builds(path: Path) -> list[str]:
    """`if X is None: X = ...` on a module global (declared `global`) or on self, not inside `with <...lock...>`."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    out = []
    for fn in (n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)):
        globs = {g for n in ast.walk(fn) if isinstance(n, ast.Global) for g in n.names}
        for node in ast.walk(fn):
            if not (isinstance(node, ast.If) and isinstance(node.test, ast.Compare) and len(node.test.ops) == 1
                    and isinstance(node.test.ops[0], ast.Is) and isinstance(node.test.comparators[0], ast.Constant)
                    and node.test.comparators[0].value is None):
                continue
            x = _target(node.test.left)
            if not x or not (x in globs or x.startswith("self.")):
                continue
            if not any(isinstance(a, ast.Assign) and any(_target(t) == x for t in a.targets) for a in ast.walk(node)):
                continue
            q, locked = node, False
            while q in parent and not locked:
                q = parent[q]
                locked = isinstance(q, ast.With) and any("lock" in ast.unparse(i.context_expr).lower() for i in q.items)
            if not locked:
                out.append(f"{node.lineno}: {x}")
    return out


def test_settings_are_read_only_in_settings_py():
    found = {_rel(p): ls for p in _py("quantlab", "strategies") if _rel(p) != SETTINGS and (ls := env_reads(p))}
    assert not found, (f"read settings through {SETTINGS} (add a field there, documented in its docstring), "
                       f"not from the environment: {found}")


def test_shared_things_are_built_under_a_lock():
    found = {_rel(p): b for p in _py(*SHARED) if (b := unlocked_lazy_builds(p))}
    assert not found, ("built lazily on a request thread without a lock; concurrent first requests would each build one (#277). "
                       f"Wrap the check and the build in `with self._lock:` (a threading.Lock made in __init__): {found}")


def test_the_checks_catch_what_they_are_for(tmp_path):
    f = tmp_path / "x.py"
    f.write_text(
        "import os\nfrom os import getenv\n_pool = None\n"
        "def pool():\n    global _pool\n    if _pool is None:\n        _pool = make()\n    return _pool\n"
        "class C:\n    def client(self):\n        with self._lock:\n            if self._c is None:\n                self._c = make()\n"
        "        return self._c\n    def other(self):\n        if self._d is None:\n            self._d = 1\n"
        "def url():\n    return os.environ.get('X')\n", encoding="utf-8")
    assert env_reads(f) == [2, 19]
    assert unlocked_lazy_builds(f) == ["6: _pool", "16: self._d"]
