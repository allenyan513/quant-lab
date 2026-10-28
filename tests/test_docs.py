"""The docs Claude loads still describe this repo: every file path CLAUDE.md
and .claude/rules/*.md name in a code span exists, and every rule file's
`paths:` globs match a file (a glob that matches nothing never loads its
rule, silently).

A span counts as a path when it has no spaces and either ends in `/` (a
folder) or has a `/` and ends in a file extension. It resolves when a file or
folder of the repo ENDS with it, because the rules name files relative to
what they are talking about (`sim/engine.py`, `src/lab.css`). Not checked:
placeholders (`<id>`), globs (`*`), URLs, `/api/...` routes, `~/...` and
`../...` paths, the web's `@/` alias, and gitignored paths (`data/qf/`,
`runs/`), which a fresh clone does not have.
A path named on purpose before it exists goes in NOT_YET, with why.

No store needed, so this runs in CI too (quant-trading's scripts/release/docs.mjs).
"""

from __future__ import annotations

import re
import shutil
import subprocess

from qf import paths

ROOT = paths.ROOT
DOCS = [ROOT / "CLAUDE.md", *sorted((ROOT / ".claude" / "rules").glob("*.md"))]

# Named in the docs before the repo has them: path -> why.
NOT_YET = {
    "ledger/": "written by the first `qf paper run` (qf/live/ledger.py)",
}

SPAN = re.compile(r"`([^`\n]+)`")
PATHLIKE = re.compile(r"(/.*\.[A-Za-z0-9]+|/)$")
SKIP = re.compile(r"\s|[<>*$]|://|^[/~@]|^\.\./")


def tracked() -> set[str]:
    """Files git knows about (tracked or new but not ignored), and every folder above them as `dir/`."""
    out = subprocess.run(["git", "ls-files", "--cached", "--others", "--exclude-standard"], cwd=ROOT,
                         capture_output=True, text=True, check=True).stdout.split("\n")
    found = set()
    for f in filter(None, out):
        found.add(f)
        parts = f.split("/")
        found.update("/".join(parts[:i]) + "/" for i in range(1, len(parts)))
    return found


def ignored(spans: list[str], tmp_path) -> set[str]:
    """The spans the repo's own .gitignore ignores - asked in an empty scratch
    repo holding only that file, so what a fresh clone sees is what counts: not
    this clone's .git/info/exclude or global excludes (a local `data` line there
    also matches qf/data/), and no worktree symlink (`data`) for git to refuse
    to look past. Paths need not exist."""
    shutil.copy(ROOT / ".gitignore", tmp_path / ".gitignore")
    git = ["git", "-c", "core.excludesFile=/dev/null", "-C", str(tmp_path)]
    subprocess.run([*git, "init", "-q"], check=True)
    out = subprocess.run([*git, "check-ignore", "--no-index", "--stdin"], input="\n".join(spans),
                         capture_output=True, text=True).stdout
    return set(out.split("\n")) - {""}


def path_spans(text: str) -> list[str]:
    return [s for s in SPAN.findall(text) if not SKIP.search(s) and PATHLIKE.search(s)]


def frontmatter_globs(text: str) -> list[str]:
    m = re.match(r"---\n(.*?)\n---\n", text, re.S)
    return re.findall(r'^\s*-\s*"([^"]+)"', m.group(1), re.M) if m else []


def glob_regex(glob: str) -> re.Pattern:
    """Claude Code's `paths:` glob: `**/` any folders (or none), `**` anything, `*` within a folder."""
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile(out + "$")


def test_path_spans_are_recognised():
    text = ("`qf/sim/engine.py` `src/lab.css` `research/blog/` `runs/<id>/` `qf/api/*.py` `/api/status` "
            "`~/Github/x/y.md` `../../.venv/bin/python` `.venv/bin/python` `qf.live.paper.ACCOUNT` "
            "`cd research/p06 && python panel.py` `r2://quant-lab/qf/` `README.md` `ledger/` `@/` "
            "`qf.data.store`")
    assert path_spans(text) == ["qf/sim/engine.py", "src/lab.css", "research/blog/", "ledger/"]


def test_globs_follow_claude_codes_rules():
    assert glob_regex("**/*.py").match("qf/data/store.py") and glob_regex("**/*.py").match("setup.py")
    assert glob_regex("qf/data/**").match("qf/data/importers/quant_stock_selection.py")
    assert not glob_regex("qf/data/**").match("qf/datax/a.py")
    assert glob_regex("qf/calendar.py").match("qf/calendar.py")
    assert not glob_regex("tests/*.py").match("tests/sub/test_x.py")


def test_gitignored_paths_are_told_apart(tmp_path):
    spans = ["data/qf/", "data/p6/monthly_panel_v1.parquet", "runs/", "web/dist/", ".venv",
             "qf/data/caps.py", "qf/data/new_module.py", "registry/", "ledger/"]
    assert ignored(spans, tmp_path) == {"data/qf/", "data/p6/monthly_panel_v1.parquet", "runs/", "web/dist/", ".venv"}


def test_every_path_the_docs_name_exists(tmp_path):
    files = tracked()
    spans = [(doc.name, s) for doc in DOCS for s in path_spans(doc.read_text())]
    assert len(spans) > 50, f"only {len(spans)} path spans found - did the docs or the pattern change?"
    skip = ignored([s for _, s in spans], tmp_path) | set(NOT_YET)
    missing = [(d, s) for d, s in spans
               if s not in skip and not any(f == s or f.endswith("/" + s) for f in files)]
    assert missing == [], "named in the docs but not in the repo (fix the doc, or add to NOT_YET with why)"


def test_not_yet_entries_are_still_missing():
    """Once a NOT_YET path exists, its entry is dead weight: drop it."""
    files = tracked()
    assert [p for p in NOT_YET if p in files] == []


def test_every_rule_file_loads_somewhere():
    files = [f for f in tracked() if not f.endswith("/")]
    dead, rules = [], [d for d in DOCS if d.parent.name == "rules"]
    assert len(rules) >= 6
    for doc in rules:
        globs = frontmatter_globs(doc.read_text())
        if not globs:
            dead.append((doc.name, "(no paths: frontmatter)"))
        dead += [(doc.name, g) for g in globs if not any(glob_regex(g).match(f) for f in files)]
    assert dead == [], "a rule glob that matches no file never loads"
