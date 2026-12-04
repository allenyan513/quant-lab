#!/usr/bin/env bash
# The check before a pull request into dev. The Claude Code hook (.claude/hooks/pre-pr.sh) runs it before `gh pr create`.
#
#   ./scripts/check.sh          ruff, the file rules (scripts/check_files.py), the fast tests of the areas this branch changed,
#                               then the web checks if web/ or docs/ changed
#   ./scripts/check.sh --all    ruff, every fast test, the web checks
#
# "Fast" = not marked @pytest.mark.slow (end-to-end runs of 2 s or more). The whole suite, slow tests included, runs in CI
# on the dev -> main release PR (.github/workflows/ci.yml); run it here only when you mean to: `uv run pytest`.
# An area = the test folder for a part of the code (AREAS below); a change the map doesn't know runs every fast test.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

all=false
[[ "${1:-}" == "--all" ]] && all=true

# Files this branch changed: committed since it left dev, plus uncommitted and untracked ones.
base=$(git merge-base HEAD origin/dev 2>/dev/null || git merge-base HEAD dev 2>/dev/null || true)
changed=$({ [[ -n $base ]] && git diff --name-only "$base"; git diff --name-only HEAD; git ls-files --others --exclude-standard; } | sort -u)
[[ -z $base ]] && all=true                          # no dev to compare with: check everything

# Path prefix -> test folders. The first matching prefix wins; "ALL" = every fast test; "" = only the always-run guards.
AREAS=(
  "quantlab/data/schemas.py ALL"  "quantlab/core/errors.py ALL"  "quantlab/testing/ ALL"  "tests/conftest.py ALL"  "pyproject.toml ALL"  "uv.lock ALL"
  "quantlab/data/ tests/data tests/core"
  "quantlab/core/ tests/core tests/jobs tests/web"
  "quantlab/doctor.py tests/core"
  "quantlab/engine/ tests/engine tests/jobs"
  "quantlab/live/ tests/engine tests/jobs tests/web"
  "strategies/ tests/engine tests/research"
  "quantlab/features/ tests/research"
  "quantlab/research/ tests/research"
  "quantlab/models/ tests/research tests/engine"
  "quantlab/api/ tests/web"
  "web/ tests/web"
  "quantlab/jobs/ tests/jobs"
  "quantlab/cli/ tests/core tests/data tests/engine tests/jobs tests/research"
  "sql/ tests/core tests/web"
  "tests/core/ tests/core"  "tests/data/ tests/data"  "tests/engine/ tests/engine"  "tests/jobs/ tests/jobs"
  "tests/research/ tests/research"  "tests/web/ tests/web"  "tests/perf_budget.json tests/web"
  "tests/test_ "  "tests/tables.json "                 # the repo-wide guards: always run anyway
  "research/02_grades_short/ tests/research tests/engine"
  "docs/ "  "research/ "  ".claude/ "  "CLAUDE.md "  "README.md "  "scripts/ "  ".github/ "  "Dockerfile tests/jobs tests/core"
)

targets=()
if ! $all; then
  while IFS= read -r f; do
    [[ -z $f ]] && continue
    hit=false
    for a in "${AREAS[@]}"; do
      prefix=${a%% *}; dirs=${a#* }
      if [[ $f == "$prefix"* ]]; then
        hit=true
        [[ $dirs == ALL ]] && all=true || targets+=($dirs)
        break
      fi
    done
    if ! $hit && [[ $f != *.md ]]; then all=true; fi  # a path the map doesn't know: everything
  done <<< "$changed"
fi

echo "== ruff"
uv run ruff check

if [[ -n $base ]]; then
  echo "== file rules (migrations, design system)"
  uv run python scripts/check_files.py "$base"
fi

echo "== pytest (fast tests)"
if $all; then
  uv run pytest -q -m "not slow"
else
  # always: the repo-wide guards in tests/*.py (boundaries, docs), well under a second
  dirs=()                                           # (no readarray: macOS ships bash 3.2)
  while IFS= read -r d; do dirs+=("$d"); done < <(printf '%s\n' tests/test_*.py ${targets[@]+"${targets[@]}"} | sort -u)
  echo "   ${dirs[*]}"
  uv run pytest -q -m "not slow" "${dirs[@]}"
fi

if $all || grep -qE '^(web|docs)/' <<< "$changed"; then   # the docs site renders docs/*.md (web/src/docs)
  echo "== web: tsc and vitest"
  pnpm --dir web install --frozen-lockfile --silent
  pnpm --dir web typecheck
  pnpm --dir web test
fi

echo "check.sh: all passed ($(git rev-parse --short HEAD))"
