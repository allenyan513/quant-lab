# Set up and open the dashboard

You will install QuantLab, download the shared data to your laptop, start the local site and sign in to your dashboard.

> [!TIP]
> **You get:** a working copy of the repo, the data in `data/`, and the dashboard at `http://localhost:5173/dashboard/` showing every strategy and the data's current version.
>
> **You need:** the read token from Allen (graders: in our submission), `git`, [uv](https://docs.astral.sh/uv/), Node.js with `pnpm` (`corepack enable` gives you the version the repo asks for), about 5 GB of free disk, and a Google account or an email address for the sign-in.

## 1. Clone and install

```bash
git clone https://github.com/allenyan513/quant-lab.git
cd quant-lab
uv sync
```

`uv sync` installs Python 3.12 and everything in `pyproject.toml` into `.venv/`, including the notebook kernel, `pytest` and `lightgbm`. After that every command runs as `uv run ...`; the command-line tool is `ql` (`uv run ql --help`).

Then make your `.env` from the example and fill in the read token: `cp .env.example .env`, and put the token after `QUANTLAB_READ_TOKEN=`. The data's address is already filled in. Two more lines are optional and also come from Allen: a database account that can read everything and add only your own study and backtest records (`QUANTLAB_DATABASE_URL`), and the sign-in address for the local dashboard (`QUANTLAB_NEON_AUTH_URL`). `.env` is not in git (the repository is public).

## 2. Pull the data

```mermaid
flowchart LR
    B[("Bucket<br/>the only copy")] --> S["Online service<br/>/files, read only"]
    S -->|"ql data pull<br/>(read token from .env)"| L["Your laptop<br/>data/"]
    L --> R["notebooks, backtests,<br/>the local dashboard"]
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

## 3. Start the local site

```bash
./scripts/dev.sh
```

This starts two things and stops both on Ctrl-C:

| Port | What |
|---|---|
| 8010 | The API (`ql admin web`): reads the database with the member account from `.env`, and the data in `data/` |
| 5173 | The web pages (Vite), reloading when you edit `web/` |

The first run installs the web packages (`pnpm --dir web install`). When it is ready it prints:

```text
Homepage: http://localhost:5173/    Dashboard: http://localhost:5173/dashboard/    API: http://localhost:8010
```

> [!WARNING]
> If something already listens on 8010 or 5173 (usually a `dev.sh` from another terminal), `dev.sh` stops it first and says which program it stopped. To run on other ports: `API_PORT=8011 WEB_PORT=5174 ./scripts/dev.sh`. The links `ql` prints still say port 5173.

These docs are on the same site, at `http://localhost:5173/docs`.

## 4. Sign in

```mermaid
sequenceDiagram
    participant B as Your browser
    participant N as QuantLab's Neon Auth
    participant A as Local API (8010)
    participant D as Database
    B->>N: sign in (Google, or email + password)
    N-->>B: a short-lived token
    B->>A: /api/... with the token
    A->>D: read the member list?
    D-->>A: not allowed for the member account
    A-->>B: you are a member (read only)
```

Open `http://localhost:5173/dashboard/`. You are sent to the sign-in page. The local site uses the same accounts as the online one, so if you already have an account there, sign in with it:

- **Continue with Google**, or
- **Create account** with your name, email and a password. Neon Auth emails you a 6-digit code; enter it on the next page (it expires after 15 minutes, check your spam folder).

Locally, everyone who signs in with a verified email is a **member**: you can open every page, and nothing on the dashboard writes. That is because the database account in `.env` may not read the member list, so the local API can't look up your real role. Your **Account** page says so, and the **Users** page is not there. Your real role applies on the online site. Details: `quantlab/api/identity.py`.

## 5. A short tour

The left sidebar has four groups; who you are is the menu at its bottom.

| Page | Address under `/dashboard` | What you see |
|---|---|---|
| **Overview** | `/` | What needs attention (data issues), every strategy with today's result file and its latest backtest, and how fresh the data is |
| **A strategy** | `/strategy/<name>` | One page per folder in `strategies/`, with tabs: **Code** (read only), **Backtests** (tick several to compare their curves), **Paper trade** (its paper account, if paper trading is on), **Live trade** (not built yet), **Outputs** (its daily result files, if they are on) |
| **+ New strategy** | `/new-strategy` | How a strategy gets here: it is a folder in git, made with `ql new` ([tutorial 3](3-first-strategy.md)) |
| **Data** | `/data` | Tabs: **Datasets** (each table's range and size), **Versions**, **Checks** (the daily data checks), **Review** (suspect values), **Security** (one stock's data) |
| **Features** | `/features` | Every feature a strategy can read, how much of the stock pool it covers, and its latest study. **All studies** lists every study |
| **Pipeline** | `/pipeline` | Under **System**. **Tonight**: what Cloud Scheduler called and when, what each call did, the night's five steps and the 21:30 check. **Records**: each run of each step (was Daily runs, `/daily`) |
| **Users** | `/users` | Under **System**, only with the users permission: accounts and roles |
| **Account** | `/account` (user menu) | Your name, sign-in method, password, sessions and role |

Your local site lists the strategy folders in **your** working copy, so a strategy you just created shows at once. The online site lists the folders on `main`.

## Instead: the fake-data site, offline

If you have no network, or want to click around without touching anything real, run a site on fake data. It needs PostgreSQL installed (it starts a throwaway database with `initdb`; on a Mac, `brew install postgresql`).

```bash
QUANTLAB_ENV_FILE= uv run python -m quantlab.api.internal.dev   # API on port 8000, fake data in data-dev/
pnpm --dir web dev                                              # in another terminal: http://localhost:5173/dashboard/
```

`QUANTLAB_ENV_FILE=` (set to nothing) makes it read no `.env`, so it uses no online database and no sign-in. The first start makes a fake data directory, `data-dev/`: 80 made-up companies from 2019 to 2024, with fake backtests, studies and daily runs. Its clock is set to 2025-01-02, the day after the fake data ends. The dashboard shows an orange **Open** banner: nobody signs in and everyone is an admin, which only tests and this server do.

## The result

Your dashboard's **Overview** lists the team's strategies (`long_12m`, `short_7d` and the examples) with their latest backtests and today's daily result files, and the top bar shows a status dot and `Data <version>`: the same version as `data/CURRENT`.

## If something goes wrong

- **`Data endpoint … rejected the token: check QUANTLAB_READ_TOKEN in .env`**: your `.env` has an old read token (they are changed from time to time). Ask Allen for the current `.env`.
- **`Data: could not reach the source of truth … using local version (none yet)`**: you are offline, or the service is down. Commands carry on with what is local; with nothing local yet, pull again when you are back online.
- **`The API did not start; see the error above`** from `dev.sh`: the lines above it are the API's own error, usually a Python error after a branch switch. Run `uv sync` and try again.
- **`Verify your email first: enter the code we sent you`**: the account exists but its email isn't verified. Sign in again and enter the 6-digit code.
- **`QUANTLAB_DATABASE_URL is not a local database`** from the fake-data site: you left out `QUANTLAB_ENV_FILE=` at the front of the command.
- **`No QUANTLAB_DATABASE_URL and no initdb`**: the fake-data site needs PostgreSQL installed.

## Next

[Explore the data in a notebook](2-explore-data.md): read prices, statements and features from Python.
