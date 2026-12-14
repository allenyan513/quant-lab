# Set up

You will install QuantLab, give it your own FMP key, and check that everything is ready.

> [!TIP]
> **You get:** a working copy of the repo, a data directory in `data/`, and `ql doctor` saying the laptop is ready.
>
> **You need:** `git`, [uv](https://docs.astral.sh/uv/), an API key from [Financial Modeling Prep](https://site.financialmodelingprep.com/) (FMP), and about 5 GB of free disk for the real data.

## 1. Clone and install

```bash
git clone https://github.com/allenyan513/quant-lab.git
cd quant-lab
uv sync
```

`uv sync` installs Python 3.12 and everything in `pyproject.toml` into `.venv/`, including the notebook kernel, `pytest` and `lightgbm`. After that every command runs as `uv run ...`; the command-line tool is `ql` (`uv run ql --help`).

## 2. Your FMP key

QuantLab's data comes from FMP, and FMP's terms don't let anyone hand that data on. So QuantLab ships no data: you pull it with your own key, it stays on your laptop, and nothing in QuantLab sends it anywhere.

```bash
cp .env.example .env
```

Then put your key after `QUANTLAB_FMP_API_KEY=` in `.env`. `.env` is not in git (the repository is public), and it is the only settings file you need.

```mermaid
flowchart LR
    F[FMP API] -->|your key| L["Your laptop<br/>data/"]
    L --> R["notebooks, backtests,<br/>paper trading"]
```

## 3. Data

A command that loads the full history from FMP into `data/` with your key is being built. Until it lands, try everything on fake data: 80 made-up companies from 2019 to 2024, with the same tables and columns as the real thing.

```bash
uv run ql admin data fake data
```

What you now have:

| Where | What |
|---|---|
| `data/CURRENT` | The name of the version you are on, like `2026-12-02T1544Z-9d8af2` |
| `data/manifests/` | One small file per version: which data files make it up |
| `data/core/`, `data/features/` | The tables, as Parquet files: prices, market caps, statements, the features table… |
| `data/mine/` | Not there yet: your own tables go here, and nothing ever syncs or cleans it ([tutorial 2](2-explore-data.md)) |
| `data/jobs/`, `data/reviews.csv` | Not there yet: the pipeline's run records and checks, and your verdicts on suspect data, written beside the data |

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
✓ Data             version 2026-12-14T0901Z-4c1e7a, up to 2024-12-31
✓ Features         the features table is here
✓ Data source      this laptop: the data directory is the only copy
✓ Strategies       6 in strategies/, every config.json reads
✓ Notebook runner  nbclient, ipykernel and scikit-learn are installed

✓ Ready
```

A `✗` line is something to fix first, and the `→` line under it says how (usually `uv sync`, or a line in `.env`).
A `!` line only limits you: with no FMP key, for example, the data can't be updated.

## The result

`uv run ql doctor` ends with `✓ Ready`, and `data/CURRENT` names your data version. `uv run ql list` shows the strategies in `strategies/` (`long_12m`, `short_7d` and the examples) and their last backtests.

## If something goes wrong

- **`Data source … the online data entry is gone`**: your `.env` is from before QuantLab was open source and still names the old shared data service. Delete the `QUANTLAB_DATA_ORIGIN` line.
- **`… is a Google Cloud bucket, which needs the cloud extra`**: `QUANTLAB_DATA_ORIGIN` points at a bucket. That is only for the optional cloud deployment ([Deploying to Google Cloud](../how-it-works/9-cloud-deployment.md)); on a laptop, delete the line.

## Next

[Explore the data in a notebook](2-explore-data.md): read prices, statements and features from Python.
