"""Whole-repo rules about files (#332 item 55; the diff-based ones are in scripts/check_files.py).
- legends/ is read-only reference (CLAUDE.md rule 6): nothing imports it.
- The data lives in the bucket, never in git (CLAUDE.md rule 2): no Parquet, DuckDB or other data files tracked.
- The repository is public (2026-12-03): no database password or token in any tracked file."""
import ast
import re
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


SECRET_PATTERNS = {
    "a Neon password": re.compile(r"npg_[0-9A-Za-z]{8,}"),
    "a database URL with a password": re.compile(r"postgres(?:ql)?://[^:\s/@]+:[^@\s]{4,}@(?!localhost|127\.0\.0\.1)"),
}

ALLOWED = {".env.dev"}      # the member account and read-only token, until the repository goes public (then it leaves git and the keys change)


def test_no_secrets_in_git():
    """Patterns everywhere; on a laptop also the literal tokens and passwords of its own .env / .env.prod (CI has neither file)."""
    from quantlab.core import settings
    literals = set()
    for name in (".env", ".env.prod"):
        if (ROOT / name).is_file():
            literals |= {v for k, v in settings.read_env_file(ROOT / name).items()
                         if len(v) >= 12 and re.search(r"TOKEN|KEY|DATABASE_URL", k)}
    found = []
    for rel in _tracked():
        path = ROOT / rel
        if rel in ALLOWED or rel.startswith("legends/") or not path.is_file() or path.stat().st_size > 5_000_000:
            continue
        text = path.read_bytes().decode("utf-8", errors="ignore")
        found += [f"{rel}: {what}" for what, rx in SECRET_PATTERNS.items() if rx.search(text)]
        found += [f"{rel}: a value from .env/.env.prod ({v[:4]}…)" for v in literals if v in text]
    assert not found, f"the repository is public; keep values in .env / .env.prod: {found}"
