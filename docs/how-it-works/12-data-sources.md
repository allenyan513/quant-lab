# Data sources: how FMP plugs in, and how to add another

QuantLab asks a data source a fixed set of questions (today's listing, a stock's prices, its statements, ...) and expects every answer as rows of QuantLab's own tables. The code that talks to one source, and knows its field names and quirks, is an *adapter*. FMP is the first one. This page shows the questions, what happens when a source can't answer one, and how to write an adapter for another source.

## Where an adapter sits

```mermaid
flowchart LR
    A["FMP API"] --> FA["FMP adapter<br/>providers/fmp/"]
    B["another source"] -.-> BA["its adapter<br/>providers/&lt;name&gt;/"]
    FA -->|"rows of QuantLab's tables"| L["Loaders<br/>load, update, delisted"]
    BA -.-> L
    L --> R["QuantLab's rules<br/>ingest/: sids, versions,<br/>market caps, delistings"]
    R --> C{Checks}
    C --> V["New version<br/>in your data/"]
```

Everything to the right of the adapters is the same whatever the source: how a code maps to a `sid`, statement versions, market caps carried through splits, delistings, the checks ([Data](2-data.md)). An adapter only fetches and translates.

| File | What is there |
|---|---|
| `quantlab/data/providers/base.py` | The questions (`Provider`'s methods), the columns of each answer (`COLUMNS`), which datasets are required (`REQUIRED`) |
| `quantlab/data/providers/fmp/` | FMP: `client.py` (rate limit, retries, traffic), `provider.py` (which endpoint answers what), `parse.py` (FMP's fields read into our columns) |
| `quantlab/data/providers/memory.py` | The smallest adapter: serves another QuantLab data directory as it stood on one day. Read it first |
| `quantlab/data/providers/__init__.py` | `SOURCES`, the names `ql data update --source` accepts; `connect()` opens one |
| `tests/data/test_providers.py` | The contract: every adapter must pass it |

## The questions

Codes go in as `{code: sid}`: QuantLab issues the sids, and an adapter puts the given sid on each row it returns. Codes use the dash spelling for classes (`BRK-B`). The column that keeps them is still called `symbol_fmp`; read it as "the source's spelling".

| Dataset | Method | Required | Answer |
|---|---|---|---|
| Listing | `listing()` | yes | The stocks trading today on NYSE, NASDAQ and AMEX |
| Profiles | `profiles(codes)` | yes | Name, exchange, CIK, ADR or not, listing date, sector |
| Prices | `prices(symbols, first, last)` | yes | Raw (unadjusted) daily bars, trading days only |
| Splits, dividends | `actions(...)`, `recent_actions(...)` | yes | Split ratio (shares after / before), raw dividend per share, on trading days |
| Statements | `statements(symbols, freq, limit)` | yes | One row per quarter or year, version 1, `known_date` = the first close after the filing |
| Market caps | `market_caps(...)` | no | Daily market cap |
| Earnings | `earnings(...)`, `earnings_between(...)` | no | Announcements with actual and estimated EPS |
| Ratings | `ratings(...)`, `ratings_since(...)` | no | Analyst upgrades and downgrades |
| Estimates | `estimates(symbols, day)` | no | Today's consensus |
| FX | `fx(currencies, first, last)` | no | Dollars per unit of each currency |
| Treasury yields | `treasury(first, last)` | no | Yields by maturity, fractions a year (FMP: `treasury-rates`, at most 90 days a call) |
| Delisted companies | `delisted()` | no | Companies that left the US exchanges, with the day |
| Code changes | `symbol_changes()` | no | Recent renames, old code to new |
| Adjusted closes | `adjusted(...)` | no | The source's own adjusted closes, only to cross-check ours |
| Quotes | `quotes(symbols)` | no | Today's market cap of many securities in few calls. With it the daily update fetches only the top 3,600 in full and watches the rest ([Which stocks are fetched each day](4-daily-pipeline.md#which-stocks-are-fetched-each-day)); without it, everything is fetched in full |

Each answer that goes by security also returns the codes it couldn't fetch. A few are logged and the run goes on; many stop it as an outage, and a rerun continues where it stopped.

## When a source lacks a dataset

A source lists what it offers in `datasets`. For an optional dataset it doesn't offer:

- **Market caps** are made from the statements: each day's cap is the latest filing's diluted shares times that day's close, carried through splits. It moves with buybacks and new shares only at the next filing.
- **FX, Treasury yields, earnings, ratings, estimates**: the loaders skip them with a log line, and the tables stay empty. Features that need them have nothing to read; statements in another currency stay unconverted.
- **Delisted companies**: skipped too, so backtests see only the companies listed today (survivorship bias). The log says so.
- **The checks** that watch a missing dataset (`caps.coverage`, `fx.coverage`, `fx.jumps`, `statements.fresh`) pass with "Skipped: the data source doesn't provide …".

## Choosing a source

```bash
uv run ql data update --source fmp
```

`--source` works only for the first load (default `fmp`). The choice is saved in `data/source.json`, and every later update of that data, including the daily pipeline, asks the same source. To switch sources, start a new `data/`.

## Adding a source

1. Make `quantlab/data/providers/<name>/` with a class that subclasses `Provider`. Set `name` (what `--source` takes; also the folder under `raw/` its responses are archived in), `title` (how messages name it) and `datasets`.
2. Write `from_settings(settings, budget)`: read your key from settings. A new key is a new setting in `quantlab/core/settings.py` and a commented line in `.env.example`, never a value in a tracked file.
3. Answer the required questions, then any optional ones. Put the parsing of the source's fields in pure functions you can test on a saved sample, as `providers/fmp/parse.py` does.
4. Add `probe(first)` (a few cheap requests: the key works, the history reaches `first`) and `estimate_calls()`, so the first load can check and show its cost before hours of work.
5. Register it in `SOURCES` in `quantlab/data/providers/__init__.py`.
6. Add a factory to `SOURCES` in `tests/data/test_providers.py` that serves the fake data through your adapter (FMP's does it with a fake FMP, `tests/data/fake_fmp.py`), and make every test there pass. Tests never call the real service.

> [!IMPORTANT]
> What a source returns is the source's data. Like FMP's, it stays on the user's laptop: an adapter downloads it there, and QuantLab never ships or serves it. Check the source's terms before you write the adapter.
