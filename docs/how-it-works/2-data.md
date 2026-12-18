# Data: from FMP to your laptop

QuantLab's data comes from Financial Modeling Prep (FMP), pulled with your own key and stored on your laptop as versioned Parquet files. This page follows a number from FMP's API to your notebook. FMP plugs in through an adapter, and another source can too: [Data sources](12-data-sources.md).

## The path of one number

```mermaid
flowchart LR
    F[FMP API] -->|"daily update<br/>(your key)"| I["Ingesters<br/>clean into tables"]
    I --> C{Checks}
    C -->|pass| V["New version<br/>in your data/"]
    C -->|block| X["Nothing committed"]
    V --> P["DataPortal<br/>point in time"]
    P --> N[Your notebook,<br/>strategy, feature]
```

Only the daily pipeline writes the tables, one checked version at a time. Every read goes through `DataPortal`, which hides what wasn't known yet ([Point in time](3-point-in-time.md)). The data is FMP's: it stays in your `data/`, and QuantLab never sends it anywhere.

## Ingest from a data source (FMP)

Three layers keep "where the data comes from" apart from "what QuantLab does with it":

| Layer | File | Job |
|---|---|---|
| Data source | `quantlab/data/providers/` | Answers QuantLab's questions (today's listing, prices, splits, statements, ...) with rows of QuantLab's own tables (`base.py` says which). FMP is `providers/fmp/`: `client.py` (rate limit, `FMP_RATE` in `quantlab/core/settings.py`: 600 calls a minute; retries with back-off on 429 and 5xx; a traffic limit per run, 10 GB, against a runaway loop; a copy of every response), `provider.py` (which endpoint answers what), `parse.py` (FMP's fields read into our columns, pure functions tested on samples) |
| Ingesters | `quantlab/data/ingest/` | QuantLab's own rules, the same for any source: codes to sids, statement versions, market caps through splits, delistings, sectors |
| Orchestration | `quantlab/data/update.py` (daily), `quantlab/data/load.py` (first load, every table in one pass), `quantlab/data/delisted.py` (companies delisted since the load start); `quantlab/jobs/setup.py` runs them in order for `ql data update` | What to fetch in which order, then check and commit |

The daily update, in order: today's list of securities, prices for the last 5 trading days (FMP's later corrections come in this way), the trading calendar, splits and dividends, market caps, statements (just announced, overdue, or due for a periodic recheck), FX rates, Treasury yields, earnings, ratings, estimates and sectors, delistings, and once a week the Fama-French factors. Then the checks, then one commit. What happens when a check fails: [The daily pipeline](4-daily-pipeline.md).

### Raw responses

Every successful FMP response of an update is archived next to the tables, as `raw/fmp/<endpoint>/<time>.jsonl.gz`, and committed with them. They are there to answer "what did FMP actually say that day?". They are not part of a version, so pulling a version from a master copy leaves them out unless you ask with `--raw` (see [below](#ql-data-pull)).

## The tables

The table specs are in `quantlab/data/schemas.py`; every write is checked against them (columns, types, unique keys, `known_date` never empty). Columns can only be added, never renamed or given a new meaning.

| Table | One row is | Notes |
|---|---|---|
| `securities` | A security (`sid`): company id, name, exchange, type, ADR flag, share class, CIK, first and last day | Types: `common`, `etf`, `fund`, `preferred`, `other` |
| `symbols` | A ticker a security used from `start_date` to `end_date` | FMP's spelling (`BRK-B`) and the public one (`BRK.B`) |
| `sectors` | A security's sector and industry from a date on | |
| `calendar` | A trading day, with a half-day flag | The days SPY has a price |
| `prices_daily` | A security's raw open, high, low, close and volume on a day | Raw: not adjusted. Split into one file per year |
| `splits` | A split: ratio on a day | Used to adjust prices |
| `dividends` | A cash dividend per share, at its ex-date | Used to adjust prices |
| `market_cap` | A security's market cap and share count on a day | One file per year |
| `fx_daily` | What one unit of a currency is worth in USD on a day | For statements reported in other currencies |
| `treasury_daily` | US Treasury yields on a day, 1 month to 30 years, as fractions a year (`0.0373` = 3.73%) | The 1-month yield is the benchmark for interest on cash. Data pulled before 2026-12-18 gets its whole history on the next update. Days the bond market was shut but the NYSE was open have no row |
| `statements` | One version of a quarterly or annual statement: 34 line items | A restatement adds a version; each version has its own `known_date` |
| `earnings` | An earnings announcement: EPS and revenue, actual and estimated | |
| `estimates` | Analysts' consensus for a future period, as of a day | |
| `ratings` | An analyst firm's rating change | |
| `delistings` | A security's last day and why | Hidden from strategies and features: for research and evaluation only |
| `ff_factors` | Fama-French factor returns on a day (from Ken French's library, not FMP) | Hidden from strategies and features |
| `wrong_values` | A price, market cap or dividend (by its ex-date) judged wrong or left out as suspect (`kind`, `sid`, `date`), copied from `reviews.csv` by the daily update | Hidden; every read leaves the value out. See [The daily pipeline](4-daily-pipeline.md#suspect-values-and-human-review) |
| `features` | A stock's features on a day of the daily (`D`) or monthly (`M`) grid | Built by the pipeline, not fetched; see [Features](7-features.md) |

Hidden tables (`visible=False` in the spec) can't be read by algorithms or features. Research reads `ff_factors` to score results.

## sids, not tickers

Tickers change and get reused. So every security gets a `sid`, a small integer that never changes, and tickers live in their own table with dates.

```mermaid
timeline
    title One security, one sid, two tickers
    2019-01-02 : sid 1234 issued : ticker OLDT
    2022-06-15 : FMP reports a rename : OLDT ends 2022-06-14
               : NEWT starts, same sid
```

- A new ticker on today's list gets the next free `sid` (`quantlab/data/ingest/securities.py`). SPY, RSP, IWM and QQQ are always sids 1 to 4.
- ETFs are never on that list (it is asked for stocks only), so the ones we keep are named in `quantlab/data/ingest/__init__.py`: `BENCHMARKS` (the four above) and `ETFS` (SHY, IEI, IEF, TLT, AGG, VEU, VWO and EMB, for allocation research). Add a ticker to `ETFS`, and the next daily update registers it and fetches its whole history from 2006; a new stock gets 3 years.
- A rename keeps the `sid`: when FMP's symbol-change list says `OLDT -> NEWT`, or when the CIK and share class match a security whose ticker just disappeared (that guess is recorded as an issue for a person to confirm).
- `company_id` is the CIK padded to 10 digits, or `S<sid>` without one: two share classes of one company share it.
- In code, turn tickers into sids with `portal.sids(["AAPL", ...])`, and back with `portal.symbols(sids)`. Both use the ticker in effect at the portal's `as_of`.
- The `symbols` table keeps two spellings: `symbol_pub` (`BRK.B`, what people write) and `symbol_fmp` (`BRK-B`, the data source's spelling, whatever the source; the name is from when FMP was the only one).

## Raw and adjusted prices

`prices_daily` stores the prices as they traded. `DataPortal.prices()` adjusts them when you read, using only the splits and dividends known at `as_of`:

| `adjust=` | Prices are | Use it for |
|---|---|---|
| `"total"` (default) | Adjusted for splits and dividends | Returns, anything over time |
| `"split"` | Adjusted for splits only | Price levels comparable over time, without dividends |
| `"raw"` | As traded that day | Comparing with a quote, checking the data |

The factor on `visible_through` is 1, so the latest adjusted price equals the latest raw price, and older prices are scaled down. Volume is adjusted the other way for splits, so price × volume doesn't jump at a split.

On the fake data, company `C005` splits 4-for-1 on 2022-06-01:

```python
from datetime import date

from quantlab.data.portal import DataPortal
from quantlab.research.read import open_store

p = DataPortal(open_store())
sid = int(p.sids(["C005"]).iloc[0])
for adjust in ("raw", "split", "total"):
    px = p.prices([sid], ("close",), first=date(2022, 5, 27), last=date(2022, 6, 2), adjust=adjust)
    print(f"{adjust:<6}", px["close"].round(2).tolist())
```

```text
raw    [381.4, 385.21, 99.11, 97.93]
split  [95.35, 96.3, 99.11, 97.93]
total  [95.35, 96.3, 99.11, 97.93]
```

The raw close drops by three quarters on the split day; the adjusted series doesn't. (`C005` pays no dividends, so `split` and `total` agree; for a dividend payer, `total` is lower before each ex-date.) A return computed on raw prices would show a 74% loss that never happened.

## Versions: the store

```mermaid
flowchart LR
    CUR["CURRENT<br/>(one line)"] --> M2["manifests/<br/>version B.json"]
    M2 -->|parent| M1["manifests/<br/>version A.json"]
    M2 --> F1["core/prices_daily/2024/<br/>c888….parquet"]
    M2 --> F2["core/splits/all/<br/>2a84….parquet"]
    M1 --> F0["core/prices_daily/2024/<br/>(older file)"]
    M1 --> F2
```

The data directory (`quantlab/data/store.py`) works like a tiny version control system:

- **Data files never change.** A file's name is a hash of its content, so a new day's prices make a new file; an untouched table keeps pointing at the same file.
- **A manifest is a version.** It lists the files of every table, with row counts, date ranges and each file's `sha256`, plus the parent version and a note.
- **`CURRENT` names the version in effect.** A commit writes the new files, then the new manifest, and switches `CURRENT` last. If anything fails before that, the old version is untouched.
- **One writer at a time.** The store doesn't enforce it; the writer holds the pipeline lock (`quantlab/data/lock.py`: a file lock on a laptop, an object with a heartbeat in a bucket).
- A `Store` you open stays on its version, so a backtest sees the same data from start to end even if a new version lands meanwhile.

On the fake data:

```bash
export QUANTLAB_ENV_FILE= QUANTLAB_DATA=/path/to/fake   # fake data: no .env read
uv run ql data versions /path/to/fake                   # the versions of a remote; a data directory works as one
uv run ql data info
```

```text
VERSION                  MADE (UTC)        WHICH        NOTE
2026-12-02T1544Z-9d8af2  2026-12-02 15:44  newest here  Fake data: features
2026-12-02T1544Z-bf8170  2026-12-02 15:44               Fake data
2026-12-02T1544Z-3990fb  2026-12-02 15:44               init
```

```text
✓ Data up to 2024-12-31  version 2026-12-02T1544Z-9d8af2
TABLE            ROWS  FILES  FROM        TO
calendar        1,510      1  2019-01-02  2024-12-31
delistings          1      1  2023-06-30  2023-06-30
dividends          72      1  2019-03-15  2024-12-16
features        7,082      6  2020-01-02  2025-01-02
market_cap    125,287      6  2019-01-02  2024-12-31
prices_daily  125,287      6  2019-01-02  2024-12-31
securities         84      1  -           -
splits              2      1  2021-03-01  2022-06-01
statements      3,053      9  2016-12-31  2024-09-30
…

  Folder       …/fake/
  Your tables  …/fake/mine/
```

`*` marks the version `CURRENT` points to. A version's name is its UTC time plus a short hash. Six files for `prices_daily` means six years: one file per year.

## Optional: a master copy, and data/ as its cache

One setting decides which way QuantLab runs: `QUANTLAB_MODE`. In `local` mode, the default on every laptop, `data/` is the only copy and none of this applies. In `cloud` mode another place, named by `QUANTLAB_DATA_ORIGIN`, holds the master copy and `data/` becomes its cache. The two must agree: cloud mode without an origin, or an origin in local mode, stops with the fix instead of quietly running the other way. The marker file `data/MIRROR` only follows the mode; it is written or removed to match it every time QuantLab starts. Cloud mode is how the owner's cloud deployment uses a bucket ([Deploying to Google Cloud](9-cloud-deployment.md)).

```mermaid
sequenceDiagram
    participant Y as Your code
    participant S as Store (data/)
    participant R as Master (bucket)
    Y->>S: open the data
    S->>R: CURRENT changed? (at most once a minute)
    R-->>S: new version name
    S->>R: new manifests only
    Y->>S: read prices 2024
    S->>R: that one file, if not local yet
    R-->>S: file (sha256 checked)
    S-->>Y: rows
```

Every machine that uses the master, the cloud service included, keeps a local data directory that is a cache of it (`quantlab/data/mirror.py`):

- Before data is opened, the machine asks the master for `CURRENT` (at most once a minute) and fetches any new manifests. No data file is downloaded yet.
- A data file is downloaded the first time a read needs it: per table, per year. Its `sha256` is checked against the manifest.
- If the master can't be reached, you get a one-line warning and keep working on the version you have.
- Writes hold the pipeline lock in the master, push the new files first, and switch the master's `CURRENT` last. The run records, checks and verdicts beside the data go up too (`quantlab/data/notes.py`).

How files move (`quantlab/data/sync.py`) depends on how the master is spelled:

| Master spelled as | Who uses it | Can write |
|---|---|---|
| `gs://<bucket>[/<prefix>]` | The optional cloud service (`quantlab/cloud/gcs.py`, needs the `cloud` extra) | Yes, under the pipeline lock |
| A local folder | Tests, a copy of a data directory | Yes |

## ql data pull

With a master copy, download a whole version at once to work offline (about 4 GB for the real data):

```bash
uv run ql data pull
```

Without an argument it pulls from your configured master (`QUANTLAB_DATA_ORIGIN`, cloud mode); with no master configured it says so. It downloads only the files you don't have yet, checks each one, and switches your local `CURRENT` last. On the fake data, pulling from a local folder into an empty directory:

```bash
QUANTLAB_ENV_FILE= QUANTLAB_DATA=/tmp/pulled uv run ql data pull /path/to/fake
```

```text
  prices_daily: 6 files
  statements: 9 files
  …
  features: 6 files
Pulled version 2026-12-02T1544Z-9d8af2: downloaded 44 files (9.6 MB), 0 already local
```

Run it again and it prints `downloaded 0 files (0.0 MB), 44 already local`.

> [!NOTE]
> `--tables prices_daily,securities` pulls only those tables, but the local manifest then lists only those tables, so the other tables can't be read until the next version arrives. Pull everything unless disk space forces you not to.

### The raw responses: `--raw`

`--raw` also downloads the archived responses under `raw/` (about 850 MB in all on 2026-12-04, a few MB more each day), to see what FMP actually sent. Pick a part of them with `--endpoint` (comma separated; an endpoint includes the folders under it) and `--from` / `--to` (the UTC day the response was archived):

```bash
uv run ql data pull --raw --endpoint historical-price-eod --from 2026-12-03 --to 2026-12-03
```

```text
  raw historical-price-eod/dividend-adjusted: 1 files
  raw historical-price-eod/light: 1 files
  raw historical-price-eod/non-split-adjusted: 1 files
Raw: downloaded 3 files (0.8 MB), 0 already local, under data/raw
```

Each file is gzip-compressed JSON lines, one request per line: the parameters sent and the data FMP answered.

```python
import gzip, json
path = "data/raw/fmp/historical-price-eod/non-split-adjusted/20261203T222733Z-0003.jsonl.gz"
lines = [json.loads(x) for x in gzip.open(path)]
lines[0]["params"]       # {'symbol': 'SPY', 'from': '2026-11-25', 'to': '2026-12-03'}
lines[0]["data"][0]      # {'symbol': 'SPY', 'date': '2026-12-03', 'adjOpen': 733.1, ...}
```

A whole backfill is much bigger: `--from 2026-11-01` on this endpoint alone was 263 MB.

> [!WARNING]
> Raw responses have no `known_date`: they are every answer FMP ever gave, so reading them in a feature, model or strategy would see the future. They are for checking the data by hand only; `tests/test_point_in_time.py` fails on a `raw/` path in that code.

## Known biases

What the data can't tell you, so label backtest results with it:

- **Survivorship bias, only partly fixed.** The securities are those trading on the first load's day, the new listings since, and 2,550 delisted companies added back from FMP's delisted list (2026-11-19). That list is fairly complete from 2021 (900 to 3,500 a year), has only 100 to 230 a year for 2016 to 2020, and almost nothing before 2016 (TIF, EMC, YHOO, LNKD, RHT and Lehman are all missing). So most companies delisted in 2006 to 2020 are still missing, more so the earlier you go. Check a main conclusion on 2021 onwards.
- **Price gaps in delisted securities.** A dozen or so of the added delisted securities have price gaps of over a year. Some are real (MXIM went to the pink sheets in 2008 and came back); some may be FMP joining two companies that reused one ticker (VLI, MRVC, NILE…: prices differ tens of times across the gap). Not handled automatically.
- **Restated statements before go-live.** The first load has only version 1 of each period, with the numbers FMP gave on the day they were fetched (possibly already restated), and known dates from FMP's current acceptance time. Since go-live the daily update adds a version only when the numbers change.
- **Placeholder acceptance times.** Some FMP statements have an acceptance time less than 10 days after the period end, a placeholder. Their known date is the period end plus 45 days (quarterly) or 90 days (annual), with `known_imputed` true.
- **Sectors.** FMP gives only the current sector. The first one seen counts as the sector all along (its row is dated at the security's first day); a row is added only when it changes.
- **Consensus estimates.** FMP keeps no history of them; we store what we see each day (in rotation) since go-live, and have nothing before.
- **Earnings announcements.** There is no before-or-after-the-open flag, so the known date is always the second trading day after the announcement.
- **Market caps.** FMP's history sometimes uses later share counts or preferred-share prices. These are flagged for review, not removed by a rule; a value judged "wrong" is left out of every read ([Suspect values and human review](4-daily-pipeline.md#suspect-values-and-human-review)).
- **Dividends.** We store FMP's raw `dividend` field, not its split-adjusted `adjDividend`, yet a few are still impossible: WHLR's three 2017 dividends of $340 a share on an $11 stock. A dividend at or above the close before its ex-date is left out of every read ([Suspect values and human review](4-daily-pipeline.md#suspect-values-and-human-review)).

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/data/providers/` | The data sources: the interface (`base.py`), FMP (`fmp/`), a reference one (`memory.py`) |
| `quantlab/data/ingest/` | QuantLab's rules per dataset; `securities.py` issues sids and follows renames |
| `quantlab/data/update.py` | The daily update, step by step |
| `quantlab/data/load.py` | The first load of history |
| `quantlab/data/schemas.py` | Every table's columns, key and partitioning |
| `quantlab/data/store.py` | Versions: manifests, `CURRENT`, content-hashed files, commit |
| `quantlab/data/mirror.py` | The local cache of a master copy: freshness, uploads |
| `quantlab/data/sync.py` | Moving files between a master copy and `data/`; `ql data pull`, `ql admin data gc` |
| `quantlab/data/lock.py` | The pipeline lock |
| `quantlab/data/notes.py` | The small files beside the data: run records, checks, issues, verdicts |
| `quantlab/data/portal.py` | `DataPortal`: sids, symbols, adjusted prices, point in time |
| `tests/core/test_store.py` | The tests that pin the version rules down |
