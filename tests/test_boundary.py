"""quant-lab is a general quant platform (2026-11-27): grading into tiers, publishing and /v1 were sweetvaluelab.com's business and are gone
(handed over to quant-trading). The platform's only output is one result file per live strategy per day (quantlab/outputs.py).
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
            return True                                   # imported by name (SUBCOMMANDS in quantlab/cli.py)
    return False


def test_the_grades_package_is_gone():
    assert not (ROOT / "quantlab" / "sweetvaluelab").exists()
    found = [p.relative_to(ROOT).as_posix() for root in ("quantlab", "strategies", "tests", "scripts")
             for p in sorted((ROOT / root).rglob("*.py")) if p != Path(__file__).resolve() and _imports_gone(p)]
    assert found == [], f"these files import {GONE}, which no longer exists: {found}"
