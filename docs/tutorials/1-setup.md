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

One command fills `data/` from FMP with your key, the first time, and keeps it up to date every time after:

```bash
uv run ql data update
```

The first time it checks your key and plan with a few calls, then says what the load will cost before fetching anything:

```text
Checking your FMP key and plan...
  History     2021-12-11 to 2026-12-11
  Securities  5,540 listed now, about 650 delisted since 2021
  FMP calls   about 81,295
  Time        about 2.3 hours at 600 calls a minute (slower if your plan allows fewer)
  Disk        about 1.5 GB in data/

Stop it any time with Ctrl-C: the same command continues where it stopped.
Start? [y/N]
```

By default it loads the last 5 years. Answer `y` and leave it running. It goes in four stages, and each one is kept as it finishes:

```mermaid
flowchart LR
    A["1. load<br/>5 years of every listed stock:<br/>prices, statements, earnings, ratings"] --> C["2. delisted<br/>companies gone in those years"]
    C --> D["3. Fama-French<br/>factors"]
    D --> E["4. features<br/>from a year after the start"]
```

Stage 2 matters for honest backtests: without the companies that went bust or were bought, a backtest only ever picks survivors. If the run stops (Ctrl-C, a lost connection, a closed laptop), run `uv run ql data update` again: finished stages are skipped and the one that stopped continues where it was. If FMP answers "too many calls" (cheaper plans allow fewer a minute), it slows down by itself.

Other options:

| Command | What it loads |
|---|---|
| `uv run ql data update --years 20` | More history in the same one pass: about 3 hours and 7 GB. Years change the disk more than the time, because FMP sends about 19 years of prices in one call. At least 2 years; the features start a year after the data. For more years later, load into a new `data/` (history isn't extended backwards) |
| `uv run ql data update --symbols AAPL,MSFT` | Just these (plus the benchmark ETFs): a few minutes, to see that your key and plan work |
| `uv run ql admin data fake data` | No FMP at all: 80 made-up companies from 2019 to 2024, with the same tables and columns as the real thing. Move it away (`mv data data-fake`) before the real load |

After the first load, run the same command once a day after the close: it brings the data to the latest close and builds the new days' features. Or let the data node do it: `uv run ql data node start` leaves a Docker container that updates the data every trading day, and `ql live start` starts it too ([Live trading](../how-it-works/11-live-trading.md#the-data-node-writes-the-data-live-nodes-only-read-it)).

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

- **`Your FMP plan does not include …`** or **`Your FMP plan has no prices for 2006-01-03`**: the plan is smaller than the load needs. For a shorter history, ask for fewer `--years`; for a missing endpoint, a bigger plan.
- **`FMP refused the key in QUANTLAB_FMP_API_KEY`**: check the key in `.env`.
- **`Load batch …: … securities could not be fetched, stopping`** or **`The delisted stage could not fetch …`**: FMP or the network is failing. Run the same command again later; it continues.
- **`data/ holds the fake data`**: move it away (`mv data data-fake`), then run `ql data update` again.
- **`QUANTLAB_DATA_ORIGIN=… is set, but QUANTLAB_MODE is local`**: your `.env` is from before QuantLab was open source (it named the old shared data service) or from the optional cloud deployment. On a laptop that keeps its own data, delete the `QUANTLAB_DATA_ORIGIN` line.
- **`… is a Google Cloud bucket, which needs the cloud extra`**: you set `QUANTLAB_MODE=cloud` with a bucket. That is only for the optional cloud deployment ([Deploying to Google Cloud](../how-it-works/9-cloud-deployment.md)); on a laptop, delete both lines.

## Next

[Explore the data in a notebook](2-explore-data.md): read prices, statements and features from Python.
