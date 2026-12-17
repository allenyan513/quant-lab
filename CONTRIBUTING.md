# Contributing to QuantLab

Thanks for helping. This page is the short version; the full path of a change, with every check on the way, is
[Shipping a change](docs/how-it-works/10-shipping-a-change.md).

## Set up

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and git.

```bash
git clone https://github.com/allenyan513/quant-lab.git
cd quant-lab
uv sync                          # Python 3.12 and every dependency, the dev tools included
uv run pytest -m "not slow" -q   # the fast tests, on fake data: no FMP key needed
```

You need your own FMP key (in `.env`, made from `.env.example`) only to pull real data: [Set up](docs/tutorials/1-setup.md).

## Make a change

1. **Start with an issue** for anything big in the core (`quantlab/engine/`, `quantlab/data/`), so we agree on the shape first.
2. **Branch from `dev`**: `feature/<topic>`, `fix/<topic>` or `chore/<topic>`. From a fork, the same names.
3. **One thing per pull request.** A feature that spans layers goes in order, each merged before the next: table, then data,
   then features or research.
4. **Run the check** before you open the pull request:

   ```bash
   ./scripts/check.sh               # ruff and the fast tests of the areas you changed (seconds to a minute or two)
   ```

5. **Open the pull request against `dev`** (`gh pr create --base dev`; the default branch is `main`). The template asks for
   **Risk**: what changed, what it affects, how you checked it (paste the last line of `check.sh`), how to roll it back.
   CI then runs every test on it.

The maintainer reviews and merges. Changes to an interface (a signature, something deleted, a column that means something
else, the daily result file format) are spelled out under Risk.

## Rules that the tests enforce

- **Read data only through `DataPortal`** (`quantlab/data/portal.py`) in features, models and strategies: it returns only
  what was known at the time, so a backtest never sees the future. [Point in time](docs/how-it-works/3-point-in-time.md).
- **Tests use fake data only** (`quantlab/testing/`): never real data, FMP or cloud services.
- **Never commit data or keys.** The data you pull is FMP's: it stays on your machine. No `.env`, no key or token in any
  tracked file.
- **Repository text is English**: code, comments, docs, commits and pull requests.
- **A change that makes a docs page untrue fixes the page** in the same pull request (`tests/test_docs.py` catches names
  that vanish).
- **`legends/` is read-only**: never import or commit it.

## Adding a data source

QuantLab reads every source through one interface. To add one (a free source, say), write an adapter:
[Data sources](docs/how-it-works/12-data-sources.md).

## Working with Claude Code

It reads [CLAUDE.md](CLAUDE.md) and the rules in `.claude/rules/` first, and a hook runs `check.sh` before it opens a
pull request.

## Reporting a security problem

Not in a public issue: see [SECURITY.md](SECURITY.md).

## License

By contributing you agree that your contributions are licensed under the [Apache License 2.0](LICENSE).
