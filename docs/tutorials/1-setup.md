# Set up

You will install QuantLab, download the shared data to your laptop, and check that everything is ready.

> [!TIP]
> **You get:** a working copy of the repo, the data in `data/`, and `ql doctor` saying the laptop is ready.
>
> **You need:** the read token from Allen (graders: in our submission), `git`, [uv](https://docs.astral.sh/uv/), and about 5 GB of free disk.

## 1. Clone and install

```bash
git clone https://github.com/allenyan513/quant-lab.git
cd quant-lab
uv sync
```

`uv sync` installs Python 3.12 and everything in `pyproject.toml` into `.venv/`, including the notebook kernel, `pytest` and `lightgbm`. After that every command runs as `uv run ...`; the command-line tool is `ql` (`uv run ql --help`).

Then make your `.env` from the example and fill in the read token: `cp .env.example .env`, and put the token after `QUANTLAB_READ_TOKEN=`. The data's address is already filled in. One more line is optional and also comes from Allen: a database account that can read everything and add only your own study and backtest records (`QUANTLAB_DATABASE_URL`). `.env` is not in git (the repository is public).

## 2. Pull the data

```mermaid
flowchart LR
    B[("Bucket<br/>the only copy")] --> S["Online service<br/>/files, read only"]
    S -->|"ql data pull<br/>(read token from .env)"| L["Your laptop<br/>data/"]
    L --> R["notebooks, backtests,<br/>paper trading"]
```

Your laptop has no access to the bucket itself. It downloads through the online service's read-only door, `/files`, with the read token from your `.env`.

```bash
uv run ql data pull
```

It reads which version is current, then downloads every file of that version that you don't have yet into `data/` in the repo, one line per table. At the time of writing the full set is about 4 GB. It looks like this (this run pulled the small fake test data, so the sizes are tiny):

```text
  prices_daily: 6 files
  statements: 9 files
  …
  market_cap: 6 files
  features: 6 files
Pulled version 2026-12-02T1544Z-9d8af2: downloaded 44 files (9.6 MB), 0 already local
```

What you now have:

| Where | What |
|---|---|
| `data/CURRENT` | The name of the version you are on, like `2026-12-02T1544Z-9d8af2` |
| `data/manifests/` | One small file per version: which data files make it up |
| `data/core/`, `data/features/` | The tables, as Parquet files: prices, market caps, statements, the features table… The raw FMP responses are not downloaded |
| `data/mine/` | Not there yet: your own tables go here, and nothing ever syncs or cleans it ([tutorial 2](2-explore-data.md)) |

You only pull once. Afterwards every `ql` command and every notebook that opens the data first asks the service whether there is a newer version (at most once a minute) and switches to it; files are then downloaded only when something reads them. If you are offline, it says so in one line and carries on with the version you have.

> [!IMPORTANT]
> `data/` is a read-only copy. Commands that would change the shared data (building features into the store, rolling back a version) are refused on your laptop. Only the daily pipeline, running code merged to `main`, writes the data. Why: [Accounts and permissions](../how-it-works/9-accounts-and-permissions.md).

Check what you got:

```bash
uv run ql data info
```

It prints the day the data reaches and each table with its row count and date range; [tutorial 2](2-explore-data.md) walks through it.

Then check the whole laptop at once:

```bash
uv run ql doctor
```

```text
✓ Python           3.12.14
✓ Settings         .env; data in …/quant-lab/data
✓ Data             version 2026-12-02T2227Z-81b05e, up to 2026-12-02
✓ Features         the features table is here
✓ Data source      reachable, latest version 2026-12-02T2227Z-81b05e
✓ Database         not used for now: backtests stay on this laptop
✓ Strategies       6 in strategies/, every config.json reads
✓ Notebook runner  nbclient, ipykernel and scikit-learn are installed

✓ Ready
```

A `✗` line is something to fix first, and the `→` line under it says how (usually `uv run ql data pull` or `uv sync`).
A `!` line only limits you: offline, the data stays at the version you have. That is fine for working alone.

## Instead: fake data, offline

If you have no network, or want to try things without touching anything real, make a fake data directory and point a command at it:

```bash
QUANTLAB_ENV_FILE= uv run ql admin data fake <dir>                          # 80 made-up companies, 2019 to 2024
QUANTLAB_ENV_FILE= QUANTLAB_DATA=<dir> uv run ql backtest momentum_framework
```

`QUANTLAB_ENV_FILE=` (set to nothing) makes it read no `.env`, so it uses no online database and no data service.

## The result

`uv run ql doctor` ends with `✓ Ready`, and `data/CURRENT` names the version you pulled. `uv run ql list` shows the team's strategies (`long_12m`, `short_7d` and the examples) and their last backtests.

## If something goes wrong

- **`Data endpoint … rejected the token: check QUANTLAB_READ_TOKEN in .env`**: your `.env` has an old read token (they are changed from time to time). Ask Allen for the current `.env`.
- **`Data: could not reach the source of truth … using local version (none yet)`**: you are offline, or the service is down. Commands carry on with what is local; with nothing local yet, pull again when you are back online.

## Next

[Explore the data in a notebook](2-explore-data.md): read prices, statements and features from Python.
