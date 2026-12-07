# QuantLab docs

QuantLab is a research and backtesting platform for US stocks. You download 20 years of point-in-time data to your laptop, study ideas in notebooks, write strategies in QuantConnect's style, and backtest them. These pages show you how, and explain how each part works underneath.

## Start here

New to QuantLab? Read these three, in order:

1. [Set up](tutorials/1-setup.md): install, pull the data, check that the laptop is ready.
2. [Write and backtest your first strategy](tutorials/3-first-strategy.md): from `ql new` to a backtest report.
3. [Point in time](how-it-works/3-point-in-time.md): the one rule behind every read. Read it before you trust a backtest.

## What is where

| You want to | Go to |
|---|---|
| Get something working, step by step | **Tutorials**: each ends with a result you can see |
| Understand how a part works, and why it was built that way | **How it works**: one mechanism per page, with a figure first |
| Look up a word or a command | **Reference**: the glossary and the `ql` commands |

## The platform in one picture

```mermaid
flowchart LR
    FMP[FMP API] -->|every weekday after the close| P[Daily pipeline<br/>Cloud Run]
    P -->|one new data version| B[(Bucket<br/>the only copy of the data)]
    B -->|ql data pull| L[Your laptop<br/>data/ is a read-only cache]
    L --> N[Notebooks<br/>research/]
    L --> S[Backtests<br/>ql backtest]
    S -->|run record| D[(Neon database)]
    S -->|run files| B
    P -->|one result file per strategy per day| B
```

The daily pipeline is the only thing that writes data. Your laptop reads a copy of it, and your backtests and studies add their own records next to everyone else's, so the whole team can list them. Details: [Architecture at a glance](how-it-works/1-architecture.md).

## Two rules to know from day one

> [!IMPORTANT]
> **Read data only through `DataPortal`** (or `self.features`, `self.history`, `self.mine` inside a strategy). It returns only what was known at the time, so a backtest can't see the future. Why: [Point in time](how-it-works/3-point-in-time.md).

> [!IMPORTANT]
> **You can't change the shared data, and that is on purpose.** Your laptop's data is read-only and your database account can only add study and backtest records. Production data changes only through code merged to `main`. Why: [Accounts and permissions](how-it-works/9-accounts-and-permissions.md).

## Keeping these pages true

The pages are Markdown files in `docs/` in the repo, read on GitHub (the website that used to show them was removed on 2026-12-07; the last commit with it is tagged `web-last`). A test, `tests/test_docs.py`, fails when a page names a file, a `ql` command or an import that no longer exists, so a change to the code that breaks a page has to fix the page in the same pull request.
