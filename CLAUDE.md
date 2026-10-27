# quant-lab

Research (P0–P14) and the qf framework. Layout and commands are in README.md.

## Where to find what

| To change | Where | Rules (`.claude/rules/`) | Design |
|---|---|---|---|
| Strategies, backtest engine, costs, analytics, factor research tools, paper ledger | `qf/` (except `data/`, `api/`), `strategies/` | `framework.md` | `docs/framework-design.md` |
| Datasets, the point-in-time rule, import / FMP update, market-cap reviews, backups | `qf/data/` | `data.md` | `docs/framework-design.md` §4, 9–10e |
| Local web pages and their api | `web/`, `qf/api/` | `web.md` | `docs/web-design.md` |
| Tests | `tests/` | `testing.md` | |
| A research stage (P0–P14, next is P15) and its write-up | `research/pNN-*/`, `docs/research-notes.md` | `research.md` | `research/README.md` |
| Any Python | | `python.md` | |

Rule files load automatically when a matching path is touched; read the design doc section before changing behaviour it describes.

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
- **After every release, bring `dev` level with `main`**: `git fetch origin && git push origin origin/main:dev`. It is a fast-forward (main is dev plus the merge commit); if git rejects it, someone committed to `main` directly — merge `origin/main` into `dev` instead, never force-push `dev`.

Branch protection is not available on this private repo's plan, so these rules are kept by convention, not enforced by GitHub.
