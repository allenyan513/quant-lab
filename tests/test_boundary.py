"""QuantLab is a general quant platform (2026-11-27): grading into tiers, publishing and /v1 were sweetvaluelab.com's business and are gone
(handed over to quant-trading). The platform's only output is one result file per live strategy per day (quantlab/live/outputs.py).
Nothing may bring the grades package back."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GONE = "quantlab.sweetvaluelab"


def _imports_gone(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name == GONE or a.name.startswith(GONE + ".") for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            if node.module == GONE or node.module.startswith(GONE + "."):
                return True
            if node.module == "quantlab" and any(a.name == "sweetvaluelab" for a in node.names):
                return True
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and node.value.startswith(GONE):
            return True                                   # imported by name (SUBCOMMANDS in quantlab/cli/__init__.py)
    return False


def test_the_grades_package_is_gone():
    assert not (ROOT / "quantlab" / "sweetvaluelab").exists()
    found = [p.relative_to(ROOT).as_posix() for root in ("quantlab", "strategies", "tests", "scripts")
             for p in sorted((ROOT / root).rglob("*.py")) if p != Path(__file__).resolve() and _imports_gone(p)]
    assert found == [], f"these files import {GONE}, which no longer exists: {found}"


def _imports_cli(path: Path) -> bool:
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name == "quantlab.cli" or a.name.startswith("quantlab.cli.") for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module and (
                node.module == "quantlab.cli" or node.module.startswith("quantlab.cli.")):
            return True
    return False


def test_core_code_never_imports_the_command_line():
    """The command line (quantlab/cli/) only parses, calls the core and prints (2026-12-03). The core never imports it, so it can
    run under another interface (the service, a notebook). The one exception is another command-line entry: python -m quantlab.jobs."""
    allowed = {"quantlab/jobs/__main__.py"}
    found = [p.relative_to(ROOT).as_posix() for p in sorted((ROOT / "quantlab").rglob("*.py"))
             if "cli" not in p.relative_to(ROOT / "quantlab").parts[:1] and p.relative_to(ROOT).as_posix() not in allowed
             and _imports_cli(p)]
    assert found == [], f"core code imports quantlab.cli: {found}"


LAYERS = ("data", "features", "models", "research", "engine", "live", "api", "jobs", "cli", "testing", "doctor")


def test_core_is_the_bottom_layer():
    """quantlab/core is the foundation every layer stands on (settings, database, run records, errors, logging): it imports none of
    them (2026-12-03). What checks every layer (ql doctor) lives above them in quantlab/doctor.py; what prints lives in quantlab/cli/."""
    found = []
    for p in sorted((ROOT / "quantlab" / "core").rglob("*.py")):
        for node in ast.walk(ast.parse(p.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                    [node.module] if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module else []
            found += [f"{p.relative_to(ROOT).as_posix()}: {n}" for n in names
                      if n.split(".")[:1] == ["quantlab"] and n.split(".")[1:2] and n.split(".")[1] in LAYERS]
    assert found == [], f"quantlab/core imports a layer above it: {found}"
