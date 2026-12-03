#!/usr/bin/env bash
# Claude Code hook (PreToolUse on Bash, set in .claude/settings.json): before `gh pr create`, check the pull request itself
# (scripts/check_pr.py), then run scripts/check.sh.
# Every other command passes straight through. A commit that already passed (clean tree) is not checked again.
# Exit 2 blocks the command, and what this prints on stderr goes back to Claude, so it can fix the failure and retry.
input=$(cat)
[[ $input == *"gh pr create"* ]] || exit 0

# Check the checkout the command runs in: the hook's input carries it as cwd, and it can be a git worktree under
# .claude/worktrees/ rather than the project root (2026-12-02: a worktree's PR was blocked by the main checkout's state).
dir=$(printf '%s' "$input" | python3 -c 'import json, sys; print(json.load(sys.stdin).get("cwd") or "")' 2>/dev/null)
cd "${dir:-${CLAUDE_PROJECT_DIR:-.}}" || exit 0
head=$(git rev-parse HEAD 2>/dev/null) || exit 0

# The pull request itself first (base, branch name, Risk, pushed): seconds, and every time
printf '%s' "$input" | uv run --quiet python scripts/check_pr.py || exit 2
stamp=$(git rev-parse --git-path "quantlab-checked/$head")
clean=false
[[ -z $(git status --porcelain) ]] && clean=true
$clean && [[ -f $stamp ]] && exit 0

log=$(mktemp)
if ./scripts/check.sh >"$log" 2>&1; then
  if $clean; then mkdir -p "$(dirname "$stamp")" && touch "$stamp"; fi
  rm -f "$log"
  exit 0
fi
{
  echo "scripts/check.sh failed, so the pull request was not opened. The last lines:"
  tail -n 60 "$log"
  echo "Fix it, commit, and run gh pr create again (the full output: $log)."
} >&2
exit 2
