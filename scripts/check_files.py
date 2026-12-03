"""Rules about which files a branch may change, checked from the git diff (#332 item 55).

    uv run python scripts/check_files.py origin/dev     # scripts/check.sh: this branch against where it left dev
    uv run python scripts/check_files.py origin/main    # CI on the dev -> main release

The rules (each from a past mistake: #290 ran migrations from an unmerged branch, #253):
  - sql/: existing migrations are never edited, renamed or deleted (production records which ones ran, by number);
    new ones are numbered on from the highest, one each (.claude/rules/sql.md).
  - a new migration's grant or revoke for qclab_member sits inside the pg_roles guard (the tests' database has no such role).
  - a new migration that drops or deletes says so in a comment line starting "-- Irreversible:", which goes under Risk in the PR.
  - web/src/design/ (the Terminal design system, copied from SweetValueLab) is not changed here (CLAUDE.md rule 7).
Whole-repo rules (no legends/ imports, no data files in git) are tests: tests/test_repo_files.py.
Exit 1 with one line per problem; nothing is printed when all is well."""
from __future__ import annotations

import re
import subprocess
import sys
from collections.abc import Callable

MIGRATION = re.compile(r"^sql/(\d{3})_[a-z0-9_]+\.sql$")
GUARD_BLOCK = re.compile(r"do\s+\$\$.*?\$\$", re.S | re.I)
MEMBER_GRANT = re.compile(r"\b(grant|revoke)\b[^;]*\bqclab_member\b", re.S | re.I)
# Loses rows or columns. Not: drop constraint / not null / default / index (structure only), on delete cascade.
DESTRUCTIVE = re.compile(r"\bdrop\s+(?!constraint\b|not\s+null\b|default\b|index\b|trigger\b|function\b|policy\b)"
                         r"|\bdelete\s+from\b|\btruncate\b", re.I)
DESIGN = "web/src/design/"


def _code(sql: str) -> str:
    """The SQL without comments, lower case."""
    sql = re.sub(r"/\*.*?\*/", " ", sql, flags=re.S)
    return re.sub(r"--[^\n]*", " ", sql).lower()


def problems(changes: list[tuple[str, str, str | None]], base_files: list[str],
             read: Callable[[str], str]) -> list[str]:
    """changes: (status, path, old path for a rename) from `git diff --name-status` (A, M, D, R, C; untracked = A).
    base_files: the files at the base. read(path): a file's text in the working tree."""
    out = []
    numbers = [int(m.group(1)) for f in base_files if (m := MIGRATION.match(f))]
    expect = max(numbers, default=0) + 1
    added = []
    for status, path, old in changes:
        for p in filter(None, (path, old)):
            if p.startswith(DESIGN):
                out.append(f"{p}: web/src/design/ is the Terminal design system, copied as is; build what is missing "
                           f"from its tokens elsewhere in web/src (CLAUDE.md rule 7), or ask Allen")
        touched_old = [p for p in (old if status.startswith("R") else None,
                                   path if status[0] in "MD" else None) if p and p.startswith("sql/") and p in base_files]
        for p in touched_old:
            verb = {"M": "edited", "D": "deleted", "R": "renamed"}[status[0]]
            out.append(f"{p}: an existing migration was {verb}; migrations never change (.claude/rules/sql.md): "
                       f"put it back and add a new one")
        if status[0] in "ARC" and path.startswith("sql/") and path.endswith(".sql"):
            added.append(path)
    for path in sorted(added):
        m = MIGRATION.match(path)
        if not m:
            out.append(f"{path}: name a migration NNN_what_it_does.sql (three digits, lower case)")
            continue
        if int(m.group(1)) != expect:
            out.append(f"{path}: the next migration number is {expect:03d}")
        expect = max(expect, int(m.group(1))) + 1
        sql = read(path)
        outside = GUARD_BLOCK.sub(lambda b: "" if "pg_roles" in b.group(0).lower() else b.group(0), _code(sql))
        if MEMBER_GRANT.search(outside):
            out.append(f"{path}: grant/revoke for qclab_member outside the pg_roles guard "
                       f"(do $$ begin if exists (select from pg_roles where rolname = 'qclab_member') then ... end if; end $$;)")
        if DESTRUCTIVE.search(_code(sql)) and not re.search(r"^\s*--\s*irreversible:", sql, re.M | re.I):
            out.append(f"{path}: drops or deletes data; add a comment line '-- Irreversible: what is lost' and "
                       f"repeat it under Risk in the PR")
    return out


def _git(*args: str) -> str:
    return subprocess.run(["git", *args], check=True, capture_output=True, text=True).stdout


def main(base: str) -> int:
    changes = []
    for line in _git("diff", "--name-status", "-M", base).splitlines():
        parts = line.split("\t")
        changes.append((parts[0], parts[-1], parts[1] if len(parts) == 3 else None))
    changes += [("A", p, None) for p in _git("ls-files", "--others", "--exclude-standard").splitlines()]
    base_files = _git("ls-tree", "-r", "--name-only", base).splitlines()

    def read(path: str) -> str:
        with open(path, encoding="utf-8") as f:
            return f.read()

    found = problems(changes, base_files, read)
    for p in found:
        print(p)
    return 1 if found else 0


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    sys.exit(main(sys.argv[1]))
