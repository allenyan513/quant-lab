"""Rules about the pull request itself (#332 item 56), checked by the Claude Code hook (.claude/hooks/pre-pr.sh) before
`gh pr create`. The hook passes its input (JSON with tool_input.command) on stdin; exit 2 blocks the command and stderr goes
back to Claude. Past: #135, #317, #320 (work that never reached dev: wrong base, branch not pushed, already merged).

  - the base is dev (`--base dev`); only the release, dev -> main, goes to main
  - the branch is feature/..., fix/... or chore/...
  - the body starts with "Risk" (CLAUDE.md "Git")
  - the branch is pushed (nothing local only) and not already merged into dev
  - when the branch touches the result file format, the budgets, the API samples or the migrations, the body says so"""
from __future__ import annotations

import json
import re
import shlex
import subprocess
import sys
from pathlib import Path

BRANCH = re.compile(r"^(feature|fix|chore)/[a-z0-9][a-z0-9._-]*$")
# Changed path prefix -> what the body must mention (any of the words), and why.
MENTION = [
    ("quantlab/live/outputs.py", ("outputs.py", "result file"), "the daily result file format (what third parties read)"),
    ("tests/perf_budget.json", ("perf_budget", "budget"), "a raised budget needs its reason (#274)"),
    ("tests/web/shapes/", ("shapes", "sample"), "a changed API sample is an interface change for the website"),
    ("tests/engine/golden/", ("golden",), "the core strategies' results moved: say why (#332 item 66)"),
    ("sql/", ("migration", "sql/"), "a migration, which Allen runs by hand before the release"),
]


def parse(command: str) -> tuple[str | None, str | None, str | None]:
    """(base, body, body file) of the `gh pr create` in a shell command. A heredoc body (`--body "$(cat <<'EOF' ...`) is read
    from the text; anything else from the parsed arguments."""
    i = command.find("gh pr create")
    rest = command[i:]
    heredoc = re.search(r"<<-?\s*'?(\w+)'?\s*\n(.*?)\n\s*\1\b", rest, re.S)
    body = heredoc.group(2) if heredoc and re.search(r"(--body|-b)\s+\"?\$\(cat", rest) else None
    flat = rest[:heredoc.start()] + rest[heredoc.end():] if heredoc else rest
    try:
        args = shlex.split(flat.split("&&")[0].split(";")[0].split("|")[0])
    except ValueError:
        args = flat.split()
    base = file = None
    for j, a in enumerate(args):
        nxt = args[j + 1] if j + 1 < len(args) else None
        if a in ("--base", "-B"):
            base = nxt
        elif a.startswith("--base="):
            base = a.split("=", 1)[1]
        elif a in ("--body-file", "-F"):
            file = nxt
        elif a.startswith("--body-file="):
            file = a.split("=", 1)[1]
        elif a in ("--body", "-b") and body is None and nxt and not nxt.startswith("$(cat"):
            body = nxt
        elif a.startswith("--body=") and body is None:
            body = a.split("=", 1)[1]
    return base, body, file


def problems(branch: str, base: str | None, body: str | None, changed: list[str], pushed: bool, merged: bool) -> list[str]:
    if branch == "dev" and base == "main":
        return []                                                     # the release: Allen's, its own rules
    out = []
    if base != "dev":
        out.append(f"the base is {base or 'not given (GitHub would use main)'}: open it with --base dev")
    if not BRANCH.match(branch):
        out.append(f"the branch is {branch}: name it feature/<topic>, fix/<topic> or chore/<topic> (from dev)")
    if body is None:
        out.append("no body found: give it with --body-file <file> (or --body), starting with Risk")
    elif not re.match(r"^[\s#*_>]*risk\b", body, re.I):
        out.append("the body must start with Risk: what changed, what it affects, how it was checked, how to roll back")
    if not pushed:
        out.append("the branch has commits that are not pushed: git push -u origin HEAD first")
    if merged:
        out.append("this branch is already merged into dev: start a new branch from dev for new work")
    text = (body or "").lower()
    for prefix, words, why in MENTION:
        if any(c.startswith(prefix) for c in changed) and not any(w in text for w in words):
            out.append(f"the branch changes {prefix} ({why}): say so in the body (mention {' or '.join(words)})")
    return out


def _git(*args: str) -> str | None:
    r = subprocess.run(["git", *args], capture_output=True, text=True)
    return r.stdout.strip() if r.returncode == 0 else None


def main() -> int:
    raw = sys.stdin.read()
    try:
        command = json.loads(raw)["tool_input"]["command"]
    except (ValueError, KeyError, TypeError):
        command = raw
    if "gh pr create" not in command:
        return 0
    base, body, file = parse(command)
    if file:
        p = Path(file).expanduser()
        body = p.read_text(encoding="utf-8") if p.exists() else None
    branch = _git("rev-parse", "--abbrev-ref", "HEAD") or "?"
    _git("fetch", "-q", "origin", "dev")
    upstream = _git("rev-parse", "@{u}")
    pushed = upstream is not None and upstream == _git("rev-parse", "HEAD")
    merged = branch != "dev" and _git("merge-base", "--is-ancestor", "HEAD", "origin/dev") is not None \
        and _git("rev-list", "--count", "origin/dev..HEAD") == "0"
    mb = _git("merge-base", "HEAD", "origin/dev")
    changed = (_git("diff", "--name-only", mb, "HEAD") or "").splitlines() if mb else []
    found = problems(branch, base, body, changed, pushed, merged)
    if found:
        print("The pull request was not opened (scripts/check_pr.py):", *(f"  - {f}" for f in found), sep="\n", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
