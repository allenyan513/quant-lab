"""The docs (docs/**/*.md, shown at /docs by web/src/docs/) stay true to the code (2026-12-02).

A page that names something that no longer exists fails here, so renaming a file or a command means fixing the docs in the same PR:

- every repo path in `code` (quantlab/..., tests/..., web/..., sql/..., docs/...) exists; a path that only exists after a tutorial step is in EXAMPLES
- every `ql ...` command in a bash block parses: its subcommands and options exist, and with no <placeholder> it parses in full
- every `from quantlab... import x` in a python block imports
- every link to another page points at a page that exists, and its #anchor at a heading on it
- every mermaid block names a diagram type
- no value from .env.dev (database password, read token) is printed: the docs are public
The paths and `ql` commands are also checked in the pages for Claude and newcomers: CLAUDE.md, README.md, .claude/rules/*.md
(#147, #189: rules that pointed at files that had moved).
"""
import argparse
import importlib
import importlib.util
import re
import shlex
from pathlib import Path

import pytest

from quantlab.cli import build_parser

REPO = Path(__file__).resolve().parents[1]
DOCS = REPO / "docs"
PAGES = sorted(DOCS.rglob("*.md"))

# paths the tutorials create on the way (they don't exist in the repo until the reader runs the step)
EXAMPLES = ("strategies/rsi_dip", "strategies/my_idea", "strategies/my_feature_study", "research/my_topic")
GENERATED = ("quantlab/api/internal/static",)   # build outputs, not in git
AGENT_PAGES = [REPO / "CLAUDE.md", REPO / "README.md", *sorted((REPO / ".claude" / "rules").glob("*.md"))]
ROOTS = ("quantlab/", "strategies/", "tests/", "web/", "scripts/", "sql/", "research/", "docs/", ".claude/", ".github/")
TOP = {"README.md", "CLAUDE.md", "pyproject.toml", "AlgorithmImports.py", ".env.dev", ".env.example", "Dockerfile", "uv.lock"}
MERMAID = ("flowchart", "graph", "sequenceDiagram", "stateDiagram", "stateDiagram-v2", "timeline", "gantt", "classDiagram", "erDiagram")
FENCE = re.compile(r"^```([^\n]*)\n(.*?)^```", re.M | re.S)


def rel(p: Path) -> str:
    return p.relative_to(REPO).as_posix()


def prose(text: str) -> str:
    """The page without its fenced blocks."""
    return FENCE.sub("", text)


def blocks(text: str, *langs: str) -> list[str]:
    return [m.group(2) for m in FENCE.finditer(text) if m.group(1).split(" ")[0] in langs]


def heading_id(text: str) -> str:
    """Same rule as headingId in web/src/docs/content.ts, after the step number is dropped."""
    text = re.sub(r"^\d+\.\s+", "", text).lower().replace("`", "")
    return re.sub(r"\s+", "-", re.sub(r"[^a-z0-9_\s-]", "", text).strip())


def anchors(page: Path) -> set[str]:
    return {heading_id(m.group(2)) for m in re.finditer(r"^(##|###) (.+)$", prose(page.read_text()), re.M)}


def test_there_are_pages():
    assert (DOCS / "index.md") in PAGES
    assert any(p.parent.name == "tutorials" for p in PAGES)
    assert any(p.parent.name == "how-it-works" for p in PAGES)


@pytest.mark.parametrize("page", PAGES, ids=rel)
def test_page_shape(page: Path):
    """One title; numbered file names in the ordered sections (the number orders the left nav)."""
    titles = re.findall(r"^# .+$", prose(page.read_text()), re.M)
    assert len(titles) == 1, f"{rel(page)}: needs exactly one '# ' title, has {titles}"
    if page.parent.name in ("tutorials", "how-it-works"):
        assert re.fullmatch(r"\d+-[a-z0-9-]+\.md", page.name), f"{rel(page)}: name it <n>-<words>.md"


def repo_paths(text: str) -> set[str]:
    spans = re.findall(r"`([^`\n]+)`", prose(text))
    for block in blocks(text, "bash", "sh", "text", "python", "py", "json", ""):
        spans += block.split()
    out = set()
    for s in spans:
        s = s.strip().strip("\"'(),;:")
        s = re.sub(r"(::[\w\[\]-]+|:\d+(-\d+)?)$", "", s)          # tests/x.py::test_y, file.py:57
        if any(c in s for c in "<>*…{} ") or "=" in s:
            continue
        if s in TOP or (s.startswith(ROOTS) and "/" in s.rstrip("/")):
            out.add(s.rstrip("/"))
    return out


@pytest.mark.parametrize("page", PAGES + AGENT_PAGES, ids=rel)
def test_named_paths_exist(page: Path):
    missing = sorted(p for p in repo_paths(page.read_text())
                     if not (REPO / p).exists() and not p.startswith(EXAMPLES + GENERATED))
    assert not missing, f"{rel(page)} names paths that don't exist: {missing}"


def subparsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    for a in parser._actions:
        if isinstance(a, argparse._SubParsersAction):
            return a.choices
    return {}


def check_command(tokens: list[str]) -> str | None:
    """None if `ql <tokens>` is a real command; otherwise what is wrong."""
    parser, used = build_parser(), []
    rest = list(tokens)
    while rest and (subs := subparsers(parser)):
        name = rest.pop(0)
        if name not in subs:
            return f"no command 'ql {' '.join(used + [name])}'"
        parser = subs[name]
        used.append(name)
    for t in rest:
        opt = t.split("=", 1)[0]
        if opt.startswith("--") and opt not in parser._option_string_actions:
            return f"'ql {' '.join(used)}' has no option {opt}"
    if not any("<" in t for t in tokens):
        try:
            build_parser().parse_args(tokens)
        except SystemExit:
            return f"'ql {' '.join(tokens)}' does not parse"
    return None


def commands(text: str) -> list[list[str]]:
    out = []
    for block in blocks(text, "bash", "sh"):
        for line in block.splitlines():
            line = re.split(r"\s+#\s", line)[0].strip()
            for part in re.split(r"\s*(?:&&|;|\|)\s*", line):
                words = shlex.split(part) if part else []
                while words and ("=" in words[0] and not words[0].startswith("-")):   # QUANTLAB_ENV_FILE=... ql ...
                    words.pop(0)
                if words[:2] == ["uv", "run"]:
                    words = words[2:]
                if words[:1] == ["ql"]:
                    out.append(words[1:])
    return out


@pytest.mark.parametrize("page", PAGES + AGENT_PAGES, ids=rel)
def test_ql_commands_exist(page: Path):
    wrong = [w for cmd in commands(page.read_text()) if (w := check_command(cmd))]
    assert not wrong, f"{rel(page)}: {wrong}"


def test_command_checker_catches_mistakes():
    assert check_command(["backtest", "momentum_top20", "--param", "top=30"]) is None
    assert check_command(["admin", "job", "start", "daily", "--as-of", "<day>"]) is None
    assert check_command(["backtets", "x"]) is not None
    assert check_command(["backtest", "x", "--nope"]) is not None
    assert commands("```bash\nQUANTLAB_ENV_FILE= uv run ql data pull   # note\n```\n") == [["data", "pull"]]


@pytest.mark.parametrize("page", PAGES, ids=rel)
def test_python_imports_resolve(page: Path):
    wrong = []
    for block in blocks(page.read_text(), "python", "py"):
        for mod, names in re.findall(r"^\s*from (quantlab[\w.]*) import ([\w, ]+)$", block, re.M):
            m = importlib.import_module(mod)
            for name in (n.split(" as ")[0].strip() for n in names.split(",")):   # "grading as G" -> grading
                if name and not hasattr(m, name) and not importlib.util.find_spec(f"{mod}.{name}"):   # a name, or a submodule
                    wrong.append(f"{mod}.{name}")
        for mod in re.findall(r"^\s*import (quantlab[\w.]*)", block, re.M):
            importlib.import_module(mod)
    assert not wrong, f"{rel(page)} imports names that don't exist: {wrong}"


@pytest.mark.parametrize("page", PAGES, ids=rel)
def test_links_resolve(page: Path):
    wrong = []
    for target in re.findall(r"\]\(([^)\s]+)\)", prose(page.read_text())):
        if target.startswith(("http://", "https://")):
            continue
        path, _, anchor = target.partition("#")
        dest = (page.parent / path).resolve() if path else page
        if path and (not path.endswith(".md") or DOCS not in dest.parents):
            wrong.append(f"{target}: not a docs page (repo files are named in `code`, not linked: the repo is private)")
        elif path and not dest.is_file():
            wrong.append(f"{target}: no such page")
        elif anchor and anchor not in anchors(dest):
            wrong.append(f"{target}: no heading #{anchor} on {rel(dest)}")
    assert not wrong, f"{rel(page)}: {wrong}"


@pytest.mark.parametrize("page", PAGES, ids=rel)
def test_mermaid_blocks_name_a_diagram(page: Path):
    for block in blocks(page.read_text(), "mermaid"):
        first = block.strip().splitlines()[0].split()[0] if block.strip() else ""
        assert first in MERMAID, f"{rel(page)}: a mermaid block starts with {first!r}"


def test_no_secrets_in_docs():
    secrets = set()
    for line in (REPO / ".env.dev").read_text().splitlines():
        if "=" in line and not line.startswith("#"):
            value = line.split("=", 1)[1].strip()
            secrets |= set(re.findall(r"npg_\w+", value))                # the database password
            if line.startswith("QCLAB_READ_TOKEN"):
                secrets.add(value)
    assert secrets
    leaked = [(rel(p), s[:6] + "…") for p in PAGES for s in secrets if s in p.read_text()]
    assert not leaked, f"the docs are public; don't print these: {leaked}"
