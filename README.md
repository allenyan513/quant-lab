# QuantLab

QuantLab is a quant trading research platform. Download 20 years of US stock data to your laptop, research it there,
write a trading strategy in QuantConnect's style and backtest it; paper trading runs strategies forward every night on simulated money; live trading is planned.

## Docs

The tutorials and the technical docs are a website: run `./scripts/dev.sh` and open http://localhost:5173/docs
(online: https://lab.sweetvaluelab.com/docs). The pages are the Markdown files in [docs/](docs/index.md), so GitHub shows them too.

Start here:

1. [Set up and open the dashboard](docs/tutorials/1-setup.md)
2. [Write and backtest your first strategy](docs/tutorials/3-first-strategy.md)
3. [Point in time](docs/how-it-works/3-point-in-time.md): the one rule behind every read

## Quick start

```bash
git clone git@github.com:allenyan513/quant-lab.git && cd quant-lab
uv sync                      # install dependencies (Python, the notebook kernel, scikit-learn)
uv run ql doctor             # is everything in place? each problem comes with the command that fixes it
uv run ql data pull          # download the data to data/ (about 4 GB, a few minutes)
```

Then the whole workflow is four commands around one strategy (`uv run ql` alone prints them):

```bash
uv run ql new my_idea        # strategies/my_idea/: research.ipynb trains a model, main.py trades with it
                             # (ql new alone asks each step: name, author, template, parameters)
uv run ql research my_idea   # run research.ipynb: split by time, train, test, save the model (it prints the test numbers)
uv run ql backtest my_idea   # run main.py from 2024 with the saved model: statistics, and report.html to open in a browser
uv run ql list               # every strategy and its last backtest
uv run ql paper start my_idea  # then trade it forward on simulated money, day by day, in a background node
```

Everything runs on your laptop. `./scripts/dev.sh` adds the local site: http://localhost:5173/ (docs at /docs, dashboard at /dashboard).

Nothing to configure: `.env.dev` in the repo already has the data endpoint (read-only) and the database account (it can read,
and add your own study and backtest records), so nothing you do locally can touch the production data or the website.

## Submit your work

- Just talk to your Claude; it reads [CLAUDE.md](CLAUDE.md) first.
- Work on a branch from `dev` (`feature/<topic>`), run `./scripts/check.sh` (CI doesn't run on PRs into `dev`; Claude runs it by itself before opening a PR),
  and open the PR against `dev` (`gh pr create --base dev`). The description starts with "Risk": what changed, what it affects, how you checked it.
  **Never push to `dev` or `main` directly.**
- Allen reviews and merges. Once it reaches `main`, the strategy shows on the online dashboard (backtests stay on your laptop for now).
- Strategies live in `strategies/<name>/`. Big changes to the core in `quantlab/` (engine, data) start with an issue.
