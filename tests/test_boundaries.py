"""The import boundaries the rules state, checked on the code itself
(.claude/rules/framework.md, data.md; quant-trading enforces its own with
eslint). Every import counts, including ones inside functions.

1. qf never imports research/ (and never edits sys.path to reach it).
2. Nothing in qf imports qf.api, except qf/api itself and the CLI that starts it.
3. The data layer (qf/data, qf/calendar.py, qf/paths.py) imports nothing else
   of qf: the point-in-time rule must not depend on a strategy or the engine.
4. A strategy reaches data only through its Context: no DataStore / Data, no
   store or update modules, no file or database reads of its own.

No store needed, so this runs in CI too.
"""

from __future__ import annotations

import ast
from pathlib import Path

from qf import paths

ROOT = paths.ROOT
QF = ROOT / "qf"

DATA_LAYER = ("qf.data", "qf.calendar", "qf.paths")
STRATEGY_BANNED_MODULES = ("qf.data.store", "qf.data.update", "qf.data.fmp", "qf.data.backup",
                           "qf.data.importers", "qf.data.caps", "qf.live", "duckdb", "pyarrow", "sqlite3")
STRATEGY_BANNED_NAMES = {"Data", "DataStore"}
READS = {"read_parquet", "read_csv", "read_json", "read_feather", "read_sql", "open"}


def rel(path: Path) -> str:
    return path.relative_to(ROOT).as_posix()


def module_of(path: Path) -> str:
    return ".".join(path.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")


def imports(path: Path) -> list[tuple[int, str, set[str]]]:
    """(line, module, names imported from it). `from qf import paths` -> ("qf.paths", {}),
    since `paths` is a module; `from qf import Data` -> ("qf", {"Data"})."""
    out = []
    for node in ast.walk(ast.parse(path.read_text(), str(path))):
        if isinstance(node, ast.Import):
            out += [(node.lineno, a.name, set()) for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:                                  # relative: resolve against the file's package
                pkg = module_of(path).split(".")
                pkg = pkg[: len(pkg) - node.level + (path.name == "__init__.py")]
                base = ".".join([*pkg, base] if base else pkg)
            for a in node.names:
                sub = f"{base}.{a.name}"
                if sub in MODULES:
                    out.append((node.lineno, sub, set()))
                else:
                    out.append((node.lineno, base, {a.name}))
    return out


# Every module and package of the repo's own code, by exact name: asking the file
# system would be wrong on macOS, where qf/Data matches the folder qf/data.
MODULES = {module_of(f) for d in ("qf", "strategies", "tests") for f in (ROOT / d).rglob("*.py")}


def within(module: str, prefixes) -> bool:
    return any(module == p or module.startswith(p + ".") for p in prefixes)


def qf_files() -> list[Path]:
    files = sorted(QF.rglob("*.py"))
    assert len(files) > 50, "qf/ looks empty - is ROOT right?"
    return files


def test_imports_are_resolved():
    """The helper itself: absolute, `from qf import <module>`, `from qf import <name>`, relative."""
    got = {(m, frozenset(n)) for _, m, n in imports(QF / "data" / "store.py")}
    assert ("qf.paths", frozenset()) in got and ("qf.data.schema", frozenset()) in got
    assert ("duckdb", frozenset()) in got
    got = {(m, frozenset(n)) for _, m, n in imports(ROOT / "tests" / "conftest.py")}
    assert ("qf", frozenset({"Data"})) in got and ("qf.paths", frozenset()) in got


def test_qf_never_reaches_into_research():
    bad = []
    for f in qf_files():
        bad += [(rel(f), line, m) for line, m, _ in imports(f) if within(m, ("research", "strategies"))]
        tree = ast.parse(f.read_text())
        bad += [(rel(f), n.lineno, "sys.path") for n in ast.walk(tree)
                if isinstance(n, ast.Attribute) and n.attr == "path"
                and isinstance(n.value, ast.Name) and n.value.id == "sys"]
    assert bad == [], "qf keeps its own copy of a research rule; it never imports research/ (framework.md)"


def test_only_the_cli_starts_the_api():
    bad = []
    for f in qf_files():
        if within(module_of(f), ("qf.api",)) or f == QF / "__main__.py":
            continue
        bad += [(rel(f), line, m) for line, m, _ in imports(f) if within(m, ("qf.api",))]
    assert bad == []


def test_the_data_layer_stands_alone():
    files = [f for f in qf_files() if within(module_of(f), DATA_LAYER)]
    assert len(files) >= 10
    bad = []
    for f in files:
        bad += [(rel(f), line, m) for line, m, _ in imports(f)
                if within(m, ("qf",)) and not within(m, DATA_LAYER)]
    assert bad == [], "the data layer may import only qf.data / qf.calendar / qf.paths (data.md)"


def test_strategies_see_data_only_through_their_context():
    files = sorted((ROOT / "strategies").glob("*.py"))
    assert len(files) >= 4
    bad = []
    for f in files:
        for line, m, names in imports(f):
            if within(m, STRATEGY_BANNED_MODULES):
                bad.append((rel(f), line, m))
            bad += [(rel(f), line, f"{m}.{n}") for n in names & STRATEGY_BANNED_NAMES]
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.Call):
                name = n.func.attr if isinstance(n.func, ast.Attribute) else getattr(n.func, "id", "")
                if name in READS:
                    bad.append((rel(f), n.lineno, f"{name}()"))
    assert bad == [], "a strategy's only way to data is its Context (framework.md, principle 1)"
