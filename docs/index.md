# QuantLab docs

QuantLab is an open-source (Apache-2.0) research and backtesting platform for US stocks. You pull years of point-in-time data (5 by default, up to 20) from FMP to your laptop with your own key, study ideas in notebooks, write strategies in QuantConnect's style, and backtest them. These pages show you how, and explain how each part works underneath.

## Start here

New to QuantLab? Read these three, in order:

1. [Set up](tutorials/1-setup.md): install, add your FMP key, check that the laptop is ready.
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
    FMP[FMP API] -->|your key| P[Daily pipeline<br/>ql admin job daily]
    P -->|one new data version| L[(Your laptop<br/>data/)]
    L --> N[Notebooks<br/>research/]
    L --> S[Backtests<br/>ql backtest]
    P -->|one result file per strategy per day| L
    L -.->|optional cloud part| B[(Bucket + service<br/>quantlab/cloud/)]
```

Everything runs on your laptop: the data, its run records and checks, your backtests and studies are files in `data/`. No database, no account. The cloud part (a bucket as the master copy and a service that runs the pipeline on a schedule) is optional. Details: [Architecture at a glance](how-it-works/1-architecture.md).

## Two rules to know from day one

> [!IMPORTANT]
> **Read data only through `DataPortal`** (or `self.features`, `self.history`, `self.mine` inside a strategy). It returns only what was known at the time, so a backtest can't see the future. Why: [Point in time](how-it-works/3-point-in-time.md).

> [!IMPORTANT]
> **The data is FMP's: it stays on your laptop.** QuantLab ships no data and never passes yours on; each user pulls with their own key. Don't commit `data/` or publish what is in it (only your own result files are yours to share). The optional cloud deployment serves only those: [Deploying to Google Cloud](how-it-works/9-cloud-deployment.md).

## Keeping these pages true

The pages are Markdown files in `docs/` in the repo, read on GitHub (the website that used to show them was removed on 2026-12-07; the last commit with it is tagged `web-last`). A test, `tests/test_docs.py`, fails when a page names a file, a `ql` command or an import that no longer exists, so a change to the code that breaks a page has to fix the page in the same pull request.
