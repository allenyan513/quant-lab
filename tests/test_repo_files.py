"""Whole-repo rules about files (#332 item 55; the diff-based ones are in scripts/check_files.py).
- legends/ is read-only reference (CLAUDE.md rule 6): nothing imports it.
- The data lives in the bucket, never in git (CLAUDE.md rule 2): no Parquet, DuckDB or other data files tracked."""
import ast
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DATA_FILES = (".parquet", ".duckdb", ".db", ".sqlite", ".feather", ".pkl", ".joblib")


def _tracked() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return out.splitlines()


def test_nothing_imports_legends():
    found = []
    for rel in _tracked():
        if not rel.endswith(".py") or rel.startswith("legends/"):
            continue
        for node in ast.walk(ast.parse((ROOT / rel).read_text(encoding="utf-8"))):
            mods = [a.name for a in node.names] if isinstance(node, ast.Import) else \
                [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            if any(m == "legends" or m.startswith("legends.") for m in mods):
                found.append(f"{rel}:{node.lineno}")
    assert not found, f"legends/ is reference only (CLAUDE.md rule 6); copy what you need instead of importing: {found}"


def test_no_data_files_in_git():
    found = [f for f in _tracked() if f.lower().endswith(DATA_FILES) or f.startswith(".pnpm-store/")]
    assert not found, ("data files belong in the bucket, not in git (CLAUDE.md rule 2); "
                       f"git rm --cached them and add them to .gitignore: {found}")
