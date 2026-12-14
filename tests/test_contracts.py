"""Small contracts (#332 item 57), each from a slip that cost a PR or more.

- Table columns are only added, never removed, renamed, retyped or moved (quantlab/data/schemas.py): readers of old
  files and the website rely on them. tests/tables.json is the committed snapshot; a new table or column is recorded with
  `UPDATE_TABLES=1 uv run pytest tests/test_contracts.py` (a removal or change still fails: say it under Risk and ask Allen).
- Every strategy's config.json is read cleanly, with paper and live trading off (not built yet).
- Repo text is English (Allen 2026-11-26, #283). Chinese stays only in research/ history, the migrations already run, and
  values that published files carry (CHINESE_VALUES below).
- Every environment variable the docs name is a real setting (#147: docs named variables nothing read)."""
import json
import os
import re
import subprocess
from pathlib import Path

import pytest

from quantlab.data.schemas import TABLES
from quantlab.engine import strategy_config

ROOT = Path(__file__).resolve().parents[1]
SNAPSHOT = ROOT / "tests" / "tables.json"


def _snapshot_now() -> dict:
    return {name: {"key": list(spec.key), "columns": dict(spec.columns)} for name, spec in sorted(TABLES.items())}


def changed_columns(old: dict, now: dict) -> list[str]:
    """What breaks "only append": a table gone, a column removed, retyped or moved, a key changed."""
    out = []
    for name, was in old.items():
        if name not in now:
            out.append(f"{name}: the table is gone")
            continue
        cols, have = list(was["columns"].items()), list(now[name]["columns"].items())
        if have[:len(cols)] != cols:
            gone = [c for c, _ in cols if c not in now[name]["columns"]]
            retyped = [c for c, k in cols if now[name]["columns"].get(c, k) != k]
            out.append(f"{name}: columns removed {gone}, retyped {retyped}, or moved (only append at the end)")
        if was["key"] != now[name]["key"]:
            out.append(f"{name}: the key changed from {was['key']} to {now[name]['key']}")
    return out


def test_table_columns_are_only_appended():
    now = _snapshot_now()
    old = json.loads(SNAPSHOT.read_text()) if SNAPSHOT.exists() else {}
    broken = changed_columns(old, now)
    assert not broken, ("table columns are only added (quantlab/data/schemas.py); this changes what old files and readers "
                        "rely on. If it is really meant, say it under Risk for Allen:\n  " + "\n  ".join(broken))
    if os.environ.get("UPDATE_TABLES"):
        SNAPSHOT.write_text(json.dumps(now, indent=1) + "\n")
    else:
        assert now == old, "a table or column was added: record it with UPDATE_TABLES=1 uv run pytest tests/test_contracts.py"


def test_the_column_check_catches_what_it_is_for():
    old = {"t": {"key": ["sid"], "columns": {"sid": "int32", "a": "float64", "b": "string"}}}
    def now(cols, key=("sid",)):
        return {"t": {"key": list(key), "columns": cols}}
    assert changed_columns(old, now({"sid": "int32", "a": "float64", "b": "string", "c": "bool"})) == []   # appended
    assert "removed ['b']" in changed_columns(old, now({"sid": "int32", "a": "float64"}))[0]
    assert "retyped ['a']" in changed_columns(old, now({"sid": "int32", "a": "string", "b": "string"}))[0]
    assert "moved" in changed_columns(old, now({"sid": "int32", "b": "string", "a": "float64"}))[0]
    assert "key changed" in changed_columns(old, now(old["t"]["columns"], ("sid", "a")))[0]
    assert changed_columns(old, {}) == ["t: the table is gone"]


def test_every_strategy_config_reads_with_live_trading_off():
    good, bad = strategy_config.load_all(ROOT / "strategies")
    assert not bad, f"these config.json files are refused: {bad}"
    on = [c.name for c in good if c.live_trade.enabled]
    assert not on, f"live trading is not built yet; live_trade.enabled must stay false: {on}"


CJK = re.compile(r"[　-〿一-鿿＀-￯]")
# Files where Chinese is a value that published files carry (result files, evaluation.json keys), so it cannot change;
# the number is how many lines may hold it. A new line with Chinese anywhere else fails.
CHINESE_VALUES = {
    "quantlab/engine/strategy_config.py": (2, "result files format 1 write the horizon as 12 个月 / 7 个交易日"),
    "quantlab/live/outputs.py": (2, "the same horizon, in the format's docs"),
    "docs/how-it-works/6-strategies.md": (4, "the same horizon, shown to readers"),
    "docs/tutorials/5-daily-outputs.md": (4, "the same horizon, shown to readers"),
    "quantlab/data/quality.py": (1, "notes written by older daily updates"),
    "quantlab/research/grading.py": (3, "evaluation.json check keys and their values"),
    "quantlab/research/lab/compare.py": (7, "the same evaluation values, translated for display"),
    "quantlab/cli/study.py": (4, "the same evaluation values"),
    "quantlab/research/daily.py": (1, "the same evaluation values"),
    "quantlab/research/plots.py": (1, "the same evaluation values"),
    "quantlab/testing/fixtures.py": (1, "fake evaluation.json keys"),
    "docs/how-it-works/8-research-tools.md": (2, "evaluation.json keys"),
    "docs/tutorials/4-study-a-feature.md": (2, "evaluation.json keys"),
    "tests/": (99, "tests check the values above"),
}
CHINESE_OK = ("research/", "legends/")
TEXT = (".py", ".md", ".ts", ".tsx", ".css", ".json", ".toml", ".yml", ".yaml", ".sh", ".sql", ".html", ".txt", ".cfg", "")


def _tracked() -> list[str]:
    try:
        out = subprocess.run(["git", "ls-files"], cwd=ROOT, check=True, capture_output=True, text=True).stdout
    except (OSError, subprocess.CalledProcessError):
        pytest.skip("not a git checkout")
    return out.splitlines()


def _migration_already_run(path: str) -> bool:
    m = re.match(r"sql/(\d{3})_", path)
    return bool(m) and int(m.group(1)) <= 48          # written before the English rule; migrations never change


def test_repo_text_is_english():
    over = {}
    for f in _tracked():
        if f.startswith(CHINESE_OK) or _migration_already_run(f) or Path(f).suffix not in TEXT or f.endswith(".ipynb"):
            continue
        try:
            lines = sum(1 for line in (ROOT / f).read_text(encoding="utf-8").splitlines() if CJK.search(line))
        except (UnicodeDecodeError, FileNotFoundError):
            continue
        allowed = next((n for k, (n, _) in CHINESE_VALUES.items() if f == k or (k.endswith("/") and f.startswith(k))), 0)
        if lines > allowed:
            over[f] = (lines, allowed)
    assert not over, ("repo text is English (#283); Chinese is kept only where published files carry it (CHINESE_VALUES in "
                      f"tests/test_contracts.py). Lines with Chinese (found, allowed): {over}")


ENV_NAME = re.compile(r"\b(?:QUANTLAB|QCLAB)_[A-Z0-9_]+\b")
# Named in the docs but not settings: each with what it is.
NOT_SETTINGS = {
    "QUANTLAB_ALERT": "the marker on alert log lines (quantlab/jobs/alerts.py)",
    "QUANTLAB_TEST_DATABASE_URL": "the tests' database (tests/conftest.py)",
    "QUANTLAB_SLOW_LIMIT": "the CI limit for unmarked tests (tests/conftest.py)",
    "QUANTLAB_NO_SKIPS": "CI: a skipped test fails the run (tests/conftest.py)",
    "QUANTLAB_CLEAN_TREE": "CI: the tests must leave git status as they found it (tests/conftest.py)",
    "QCLAB_INVITE_CODE": "retired 2026-11-28; the deploy notes say to delete it",
    "QCLAB_RUNNER_URL": "retired with the runner service (2026-11-29)",
    "QCLAB_RUNNER_TOKEN": "retired with the runner service (2026-11-29)",
    **{f"QCLAB_{n}": "the name before 2026-12-06 (now QUANTLAB_...); the deploy notes say to rename it on Cloud Run"
       for n in ("DATABASE_URL", "API_TOKEN", "READ_TOKEN", "NEON_AUTH_URL", "ADMIN_EMAILS")},
    "QUANTLAB_NEON_AUTH_URL": "retired with the website (2026-12-07); the deploy notes say to delete it",
    "QUANTLAB_ADMIN_EMAILS": "retired with the website (2026-12-07); the deploy notes say to delete it",
    "QUANTLAB_DATABASE_URL": "retired with the database (2026-12-14); the deploy notes say to delete it",
}


def test_env_vars_the_docs_name_are_settings():
    pages = [ROOT / "CLAUDE.md", ROOT / "README.md", *sorted((ROOT / "docs").rglob("*.md")),
             *sorted((ROOT / ".claude" / "rules").glob("*.md"))]
    named = {n: p.relative_to(ROOT).as_posix() for p in pages for n in ENV_NAME.findall(p.read_text(encoding="utf-8"))}
    settings = (ROOT / "quantlab" / "core" / "settings.py").read_text(encoding="utf-8")
    unknown = {n: page for n, page in named.items() if n not in settings and n not in NOT_SETTINGS}
    assert not unknown, ("the docs name environment variables that quantlab/core/settings.py does not read; fix the name, "
                         f"add the setting, or list it in NOT_SETTINGS with what it is: {unknown}")
