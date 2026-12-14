"""The service stays light, checked from the code alone (#332 item 53: no data libraries at module level in quantlab/cloud/,
the service's code since 2026-12-14; before, quantlab/api/).

Importing the data libraries cost about 4.4 s of every cold Cloud Run start (#268); slips came back again and again (#210-#217,
#256-#275, #309, #316). The service now serves only /tasks, /files and /health (the dashboard API went with the website, 2026-12-07).
This check needs nothing and takes well under a second. It follows every module-level import from quantlab/cloud/ through quantlab/ (imports
inside functions are fine: they run only when an endpoint needs them), and fails on a chain that reaches a data library."""
import ast
import sys
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HEAVY = {"pandas", "numpy", "pyarrow", "duckdb", "exchange_calendars", "scipy", "statsmodels", "sklearn", "lightgbm"}


def _module_file(module: str) -> Path | None:
    base = ROOT.joinpath(*module.split("."))
    for p in (base.with_suffix(".py"), base / "__init__.py"):
        if p.exists():
            return p
    return None


def _is_type_checking(node: ast.If) -> bool:
    t = node.test
    return (isinstance(t, ast.Name) and t.id == "TYPE_CHECKING") or (isinstance(t, ast.Attribute) and t.attr == "TYPE_CHECKING")


def _top_statements(body: list[ast.stmt]):
    """The statements that run on import: the module body, into if/try/with blocks, not into functions, classes or TYPE_CHECKING."""
    for node in body:
        if isinstance(node, ast.If):
            if not _is_type_checking(node):
                yield from _top_statements(node.body)
                yield from _top_statements(node.orelse)
        elif isinstance(node, ast.Try):
            for part in (node.body, node.orelse, node.finalbody, *(h.body for h in node.handlers)):
                yield from _top_statements(part)
        elif isinstance(node, ast.With):
            yield from _top_statements(node.body)
        else:
            yield node


@cache
def imports_on_load(module: str) -> tuple[str, ...]:
    """Modules that importing `module` (a quantlab module) imports right away."""
    path = _module_file(module)
    if path is None:
        return ()
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    out = []
    for node in _top_statements(ast.parse(path.read_text(encoding="utf-8")).body):
        if isinstance(node, ast.Import):
            out += [a.name for a in node.names]
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                parts = package.split(".")
                base = ".".join(parts[:len(parts) - node.level + 1] + ([node.module] if node.module else []))
            else:
                base = node.module or ""
            out.append(base)
            out += [f"{base}.{a.name}" for a in node.names if _module_file(f"{base}.{a.name}")]   # from pkg import module
    # importing a.b.c runs a/__init__.py and a/b/__init__.py first
    for m in list(out):
        parts = m.split(".")
        out += [".".join(parts[:i]) for i in range(1, len(parts))]
    return tuple(dict.fromkeys(out))


def heavy_chains(start: str) -> list[list[str]]:
    """Every shortest chain of module-level imports from `start` to a data library."""
    chains, seen, todo = [], {start}, [[start]]
    while todo:
        chain = todo.pop(0)
        for m in imports_on_load(chain[-1]):
            if m.split(".")[0] in HEAVY:
                chains.append([*chain, m])
            elif m.startswith("quantlab") and m not in seen:
                seen.add(m)
                todo.append([*chain, m])
    return chains


def _console_modules() -> list[str]:
    return [".".join(p.relative_to(ROOT).with_suffix("").parts).removesuffix(".__init__")
            for p in sorted((ROOT / "quantlab" / "cloud").rglob("*.py"))]


def test_console_modules_load_no_data_library():
    found = {m: c for m in _console_modules() if (c := heavy_chains(m))}
    assert not found, (
        "these console modules load a data library as soon as they are imported (about 4.4 s of every cold start, #268); "
        "import it inside the function that computes with it:\n" + "\n".join(
            f"  {' -> '.join(c)}" for chains in found.values() for c in chains[:1]))


def test_console_reads_config_json_only_through_strategy_config():
    """A strategy's config.json is read only by quantlab/engine/strategy_config.py, which checks it (.claude/rules/web.md)."""
    found = []
    for p in sorted((ROOT / "quantlab" / "cloud").rglob("*.py")):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Constant) and node.value == "config.json":
                found.append(f"{p.relative_to(ROOT).as_posix()}:{node.lineno}")
    assert not found, f"read config.json through quantlab/engine/strategy_config.py, not by path: {found}"


def test_the_chain_follower_sees_through_packages(tmp_path, monkeypatch):
    pkg = tmp_path / "quantlab" / "api"
    pkg.mkdir(parents=True)
    (tmp_path / "quantlab" / "__init__.py").write_text("")
    (pkg / "__init__.py").write_text("")
    (pkg / "page.py").write_text("from typing import TYPE_CHECKING\nfrom . import helper\nif TYPE_CHECKING:\n    import numpy\n")
    (pkg / "helper.py").write_text("def f():\n    import duckdb\ntry:\n    import pandas as pd\nexcept ImportError:\n    pd = None\n")
    (pkg / "fine.py").write_text("def f():\n    import pandas\n")
    monkeypatch.setattr(sys.modules[__name__], "ROOT", tmp_path)
    imports_on_load.cache_clear()
    try:
        assert heavy_chains("quantlab.api.page") == [["quantlab.api.page", "quantlab.api.helper", "pandas"]]
        assert heavy_chains("quantlab.api.fine") == []
    finally:
        imports_on_load.cache_clear()
