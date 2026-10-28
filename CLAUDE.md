# quant-lab

Research (P0–P14) and the qf framework. Layout and commands are in README.md.

## Where to find what

| To change | Where | Rules (`.claude/rules/`) | Design |
|---|---|---|---|
| Strategies, backtest engine, costs, analytics, factor research tools, paper ledger | `qf/` (except `data/`, `api/`), `strategies/` | `framework.md` | #83 |
| Datasets, the point-in-time rule, import / FMP update, market-cap reviews, backups | `qf/data/` | `data.md` | #83 §4, 9–10e |
| Local web pages and their api | `web/`, `qf/api/` | `web.md` | #84 |
| Tests | `tests/` | `testing.md` | |
| A research stage (P0–P14, next is P15) and its write-up | `research/pNN-*/`, #85 (notes) | `research.md` | `research/README.md` |
| Any Python | | `python.md` | |

Rule files load automatically when a matching path is touched; read the design doc section before changing behaviour it describes. Two of their hard rules are checked by tests that run in CI too: every path the docs name still exists (`tests/test_docs.py`), and the import boundaries hold (`tests/test_boundaries.py`). Roadmap and progress live in GitHub issues (epic #37), not in this file or the rules.

**Design docs live in GitHub issues, not in the repo** (Allen, 2026-10-28: a doc kept in the repo goes stale as the code changes). They are the issues labelled `documentation`: #83 the qf framework design ("design doc 10e" in code means its section 10e), #84 the local web design, #85 the research notes (one conclusion section per stage), #86 data-quality voting, #87 the QuantConnect gap table, #51 the IB Gateway research. Read one with `gh issue view 83` (or `gh api repos/allenyan513/quant-lab/issues/83 --jq .body`). When a decision changes, edit the issue body and add a comment saying what changed and why. The repo keeps this file, the rule files and the READMEs; do not bring back a docs folder or add design write-ups as files - open a `documentation` issue instead.

## Git / branch workflow (hard rules)

**Three layers** (since 2026-10-26, same as quant-trading): `feat/* | fix/* | chore/*` → **`dev`** → **`main`**.

- **`main` is the released line.** Nothing is merged into `main` except a release PR from `dev`.
- **`dev` is the integration branch.** Every work branch starts from it and goes back into it. Changes collect there and ship to `main` together as one release.
- **Branch names use exactly three prefixes**: `feat/*` (new behaviour, a new study), `fix/*` (a bug), `chore/*` (tooling, deps, config, docs, refactors with no behaviour change).

**CI runs only on the release PR.** `.github/workflows/ci.yml` runs on PRs whose base is `main` — the `dev → main` PR. A work-branch PR into `dev` gets no CI, so **before pushing a work branch, run `.venv/bin/python -m pytest` locally** and say in the PR that it passed. The local run is the one that counts: CI has no `data/` (gitignored), so every test that needs the qf store skips there. Do not widen the CI triggers to get a green check on a work branch.

- **A work branch**: `git fetch origin && git checkout -b <feat|fix|chore>/<topic> origin/dev` → local tests → push → `gh pr create --base dev`. **Always pass `--base dev`** — the GitHub default branch is still `main`, and a PR opened without it targets the release line.
- **Before adding commits to an existing branch, confirm its PR has not merged**: `gh pr view <branch> --json state,mergedAt`. `MERGED`/`CLOSED` → open a new branch off the latest `origin/dev`. A merged PR ends that branch's life.
- **To rescue commits stranded on a dead branch**: branch off `origin/dev` → `git cherry-pick` → push → new PR into `dev`.
- **A release**, only when the owner says `dev` is ready: `gh pr create --base main --head dev`, listing the work PRs it carries. CI runs on this PR; merge it with a **merge commit** (never squash or rebase, or `dev` and `main` diverge).
- **Every PR description opens with its risk**: a `## 风险` section before the details — one word, **low / medium / high**, then why. Allen reads it to decide whether to merge, so a PR without one is not ready. Rate it by what a mistake would cost, not by the size of the diff. In this repo the cost is mostly **wrong or silently changed results**, so cover:
  - **Which results change**: backtest or study numbers, the reproduction tests (`test_reproduce_p10.py`, `test_matches_research.py`, `test_model_score.py` — passed unchanged, or why a pinned number moved), registry versions (a strategy's source / params / defaults change its version hash, so earlier trials stop counting toward it).
  - **Which state it touches**: the store (`data/qf/` — does it need `qf data import` or a rerun of `update`?), `qf/data/cap_reviews.csv`, `ledger/` (anything that changes how a decision is made or filled is **high** once a strategy trades on paper), `registry/`.
  - **How it was checked, and what was not**: the local `pytest` run, a rerun against a known number, a look at the web page; paths no test reaches, behaviour that only shows at the next month end or `data update`.
  - **How to undo it**: usually a revert; say so when it is not (a store rebuilt from a new import, a ledger period already written).

  Low: docs, tests, a web page reading existing results. High: the point-in-time rule, `known` timing, the engines, costs, `eligible`, the update, anything the paper ledger runs on.
- **After every release, bring `dev` level with `main`**: `git fetch origin && git push origin origin/main:dev`. It is a fast-forward (main is dev plus the merge commit); if git rejects it, someone committed to `main` directly — merge `origin/main` into `dev` instead, never force-push `dev`.

Branch protection is not available on this private repo's plan, so these rules are kept by convention, not enforced by GitHub.
