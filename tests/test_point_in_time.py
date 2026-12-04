"""CLAUDE.md rule 1 as a test: features, models and strategies read data only through `DataPortal`, which returns only rows
knowable at "now" (.claude/rules/point-in-time.md). A read around it can see the future, and a backtest that sees the future
looks better than anything that can be traded, with nothing failing. Past slips: #317 (`store.sql` in a dataset), #319, #324.

The code is parsed, not run, so this takes well under a second. When it fails, read data through the portal you were handed
(`portal.prices(...)`, `portal.features(...)`, `portal.table(...)`); never open the store, Parquet or DuckDB yourself."""
import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# The code that computes: every file here is checked, new ones included.
COMPUTE = ("quantlab/features", "quantlab/models", "strategies")
# Files in those folders that build and save rather than compute; they are allowed to open the store. Each with its reason.
BUILDERS = {
    "quantlab/features/api.py": "builds the features table day by day (portal.at(day)) and writes it",
    "quantlab/cli/features.py": "the `ql features` commands: open the store, run the build, push a backfill",
    "quantlab/features/coverage.py": "counts how full each feature is, for the data quality page",
}
# Modules the code that computes must not import.
BANNED_MODULES = {
    "quantlab.data.store": "opens the data around DataPortal",
    "pyarrow": "reads Parquet around DataPortal",
    "duckdb": "reads the data files around DataPortal",
    "quantlab.research": "research code sees the future (DataPortal with no as_of)",
    "quantlab.data.sync": "downloads files of the bucket around DataPortal",
}
# Names the code that computes must not use (an attribute, or a call by that name).
BANNED_NAMES = {
    "read_parquet": "reads Parquet around DataPortal",
    "store": "portal.store is the whole store, future included",
    "market_portal": "the brokerage's view, which includes what a strategy may not know yet",
}
# A path into raw/ (the archived FMP responses, `ql data pull --raw`): every response ever fetched, with no known_date
# to cut it at "now". For checking the data by hand, never for computing.
RAW_PATH = "raw/"
# Reading the system clock: "today" comes from the run (the rating day, the algorithm's time), never from the machine.
CLOCK = {"today", "now", "utcnow"}

# DataPortal(store) with no as_of sees everything, future included. Outside quantlab/research/ it is allowed only as the
# base that .at(day) portals are made from, or for calendar and latest-day lookups (CLAUDE.md rule 1). These are the
# places that do it today; a new one fails until it is added here with its reason (and Allen agrees in the PR).
FULL_PORTALS = {
    "quantlab/api/internal/data.py": (1, "the data quality page: what is stored, quarantined rows included"),
    "quantlab/data/update.py": (1, "the daily update checks the staged data before publishing it"),
    "quantlab/engine/context.py": (1, "the engine's base portal; the algorithm only gets .at(now) views of it"),
    "quantlab/cli/features.py": (3, "the base the feature build makes portal.at(day) from"),
    "quantlab/cli/research.py": (1, "ql admin study feature: which columns the features table has (was in quantlab/research/ until 2026-12-03)"),
    "quantlab/features/coverage.py": (1, "coverage of the whole features table"),
    "quantlab/jobs/steps.py": (2, "the pipeline's base portal (calendar, latest day), handed to the feature build"),
    "quantlab/testing/fixtures.py": (1, "fake data for tests"),
}


def _files(*folders: str) -> list[Path]:
    return [p for f in folders for p in sorted((ROOT / f).rglob("*.py"))]


def _rel(p: Path) -> str:
    return p.relative_to(ROOT).as_posix()


def _imports(tree: ast.AST):
    """(line, module) for every import, `from x import y` giving both x and x.y."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                yield node.lineno, a.name
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            yield node.lineno, node.module
            for a in node.names:
                yield node.lineno, f"{node.module}.{a.name}"


def _banned(module: str) -> str | None:
    for b, why in BANNED_MODULES.items():
        if module == b or module.startswith(b + "."):
            return why
    return None


def problems(path: Path) -> list[str]:
    """Rule 1 broken in one file of the code that computes: 'line: what, why'."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    first: dict[int, str] = {}                            # one finding per import line
    for line, m in _imports(tree):
        if (why := _banned(m)) and line not in first:
            first[line] = f"{line}: imports {m} ({why})"
    out = list(first.values())
    for node in ast.walk(tree):
        name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None
        if name in BANNED_NAMES:
            out.append(f"{node.lineno}: uses .{name} ({BANNED_NAMES[name]})")
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and RAW_PATH in node.value:
            out.append(f"{node.lineno}: reads raw/ (archived responses, not cut at \"now\")")
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            f = node.func
            if f.attr in CLOCK:
                out.append(f"{node.lineno}: {ast.unparse(f)}() reads the machine's clock; use the run's day")
            if f.attr == "at" and len(node.args) == 1 and isinstance(node.args[0], ast.Constant) \
                    and node.args[0].value is None:
                out.append(f"{node.lineno}: .at(None) sees the future; use .at(day)")
    return sorted(set(out), key=lambda s: int(s.split(":")[0]))


def full_portals(path: Path) -> list[int]:
    """Lines that make DataPortal(...) with no as_of (neither the second argument nor as_of=, or as_of=None)."""
    lines = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if not isinstance(node, ast.Call):
            continue
        f = node.func
        if (f.id if isinstance(f, ast.Name) else f.attr if isinstance(f, ast.Attribute) else None) != "DataPortal":
            continue
        as_of = node.args[1] if len(node.args) > 1 else next((k.value for k in node.keywords if k.arg == "as_of"), None)
        if as_of is None or (isinstance(as_of, ast.Constant) and as_of.value is None):
            lines.append(node.lineno)
    return sorted(lines)


def test_code_that_computes_reads_only_through_the_portal():
    found = {_rel(p): ps for p in _files(*COMPUTE) if _rel(p) not in BUILDERS and (ps := problems(p))}
    assert not found, "CLAUDE.md rule 1 (read data only through DataPortal) is broken:\n" + "\n".join(
        f"  {f}:{p}" for f, ps in found.items() for p in ps)


def test_builders_still_exist():
    gone = [f for f in BUILDERS if not (ROOT / f).exists()]
    assert not gone, f"remove these from BUILDERS in tests/test_point_in_time.py: {gone}"


def test_portals_that_see_the_future_only_where_agreed():
    have = {_rel(p): ls for p in _files("quantlab")
            if "research" not in p.relative_to(ROOT).parts and _rel(p) != "quantlab/data/portal.py"
            and (ls := full_portals(p))}
    new = {f: ls for f, ls in have.items() if len(ls) > FULL_PORTALS.get(f, (0, ""))[0]}
    assert not new, (
        "DataPortal(...) with no as_of sees the future, and is allowed outside quantlab/research/ only as a base for "
        ".at(day) or for calendar lookups. New ones (hand the code portal.at(day) instead, or add the file to FULL_PORTALS "
        "with its reason and say so under Risk in the PR):\n" + "\n".join(f"  {f}: lines {ls}" for f, ls in new.items()))
    fewer = {f: (n, len(have.get(f, []))) for f, (n, _) in FULL_PORTALS.items() if len(have.get(f, [])) < n}
    assert not fewer, f"lower these counts in FULL_PORTALS (allowed, found): {fewer}"


def test_the_check_catches_the_slips_it_is_for(tmp_path):
    bad = tmp_path / "bad.py"
    bad.write_text(
        "from datetime import date\n"
        "from quantlab.data.store import Store\n"
        "import pandas as pd\n"
        "def f(portal):\n"
        "    a = portal.store.sql('select 1')\n"
        "    b = pd.read_parquet('data/prices')\n"
        "    c = date.today()\n"
        "    d = portal.at(None)\n"
        "    from quantlab.research import panel\n"
        "    e = open(root + '/raw/fmp/profile/x.jsonl.gz')\n"
        "    from quantlab.data.sync import pull_raw\n"
        "    return portal.at(c).prices()\n", encoding="utf-8")
    got = problems(bad)
    assert [p.split(":")[0] for p in got] == ["2", "5", "6", "7", "8", "9", "10", "11"], got
    ok = tmp_path / "ok.py"
    ok.write_text("def f(portal, day):\n    return portal.at(day).prices(fields=('close',), adjust='raw')\n", encoding="utf-8")
    assert problems(ok) == []
    portals = tmp_path / "portals.py"
    portals.write_text("DataPortal(s)\nDataPortal(s, None)\nDataPortal(s, as_of=None)\nDataPortal(s, d)\n"
                       "DataPortal(s, as_of=d)\n", encoding="utf-8")
    assert full_portals(portals) == [1, 2, 3]
