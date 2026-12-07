# Accounts and permissions

QuantLab has two database accounts and two tokens. This page says what each one opens, what you can and can't do from your laptop, and why the shared data is out of your reach on purpose.

## Why it is set up this way

```mermaid
flowchart LR
    C["Code merged to main"] --> P["Daily pipeline<br/>on Cloud Run"]
    P -->|the only writer| B[("Bucket<br/>one copy of the data")]
    B -->|read-only| L1[Laptop 1]
    B -->|read-only| L2[Laptop 2]
    B -->|read-only| L3[Laptop …]
```

There is one copy of the data, in the bucket, and only production code writes it. Everyone's backtests then run on the same numbers, a result can be traced to one data version, and no laptop can break the data for the others, by accident or otherwise. To change the data you change the code that makes it, open a pull request, and the pipeline applies it once it is merged to `main` ([Shipping a change](10-shipping-a-change.md)).

Your own work is the exception: your studies are added next to everyone else's, so the whole team can list them (`ql admin study list`). Adding is allowed; changing what is there is not. Backtests stay on the laptop that ran them.

## Two database accounts

Both accounts open the same Neon database, `qclab`. There is no separate development database.

| Account | Who has it | What it may do |
|---|---|---|
| `qclab_writer` | The Cloud Run service, and the owner's `~/.config/quantlab/prod.env` | Owns every table: reads, writes, runs migrations |
| `qclab_member` | Teammates who ask Allen for it (`QUANTLAB_DATABASE_URL` in `.env`, optional; not in git) | Reads every table except `lab_members`; adds and updates study records. Nothing else |

The member account's write grants, table by table:

| Table | `qclab_member` may | Granted in |
|---|---|---|
| `experiments` (studies; backtests until 2026-12-07) | `insert`, `update` | `sql/043_cloud_backtests.sql` |
| `backtest_curves` (equity curves; nothing writes it since 2026-12-07) | `insert` | `sql/040_backtest_curves.sql` |
| `lab_members` (an old member list, no longer used) | nothing, not even read | `sql/048_member_no_lab_members.sql` |
| Every other table | read | By hand on the database (see the note) |

No delete, no new tables. A write the account isn't allowed is refused by the database itself, so no code path can get around it.

> [!NOTE]
> The member account's read access (and the "tables created later are readable too" default) was set up by hand on the production database; no file in `sql/` creates it. A new migration that teammates must write to adds its own grant, guarded so it also runs in the tests' temporary database, where the role doesn't exist: `if exists (select from pg_roles where rolname = 'qclab_member') then grant … end if`.

## Two tokens

Machines prove who they are with a token in `Authorization: Bearer ...`. The values are never in these pages.

| Token | Who has it | Opens |
|---|---|---|
| `QUANTLAB_API_TOKEN`, the master token | Cloud Scheduler, the owner (`~/.config/quantlab/prod.env`) | `/tasks` (run the pipeline), `/files` (read, and add run files) |
| `QUANTLAB_READ_TOKEN`, the read token | Every teammate: Allen hands it out for `.env` (graders find it in the submission) | `/files` only: download the data, and add the files of a registered run |

```mermaid
flowchart LR
    M[Master token] --> T["/tasks"]
    M --> F["/files"]
    R[Read token] --> F
```

What `/files` allows with either token (`quantlab/api/files.py`):

- `GET` `CURRENT` and anything under `manifests/`, `core/`, `features/`, `models/`, `runs/`, `results/`, `paper/`, `raw/` (the archived FMP responses, since 2026-12-04).
- `PUT` a file under `runs/<run_id>/`, only if that `run_id` is already registered in `experiments`, at most 30 MB, and **write-once**: the same bytes again are fine (a retried upload), different bytes are a 409.
- Nothing else. Your laptop's client refuses other writes before they are even sent.

A service with neither token configured checks nothing. That is only for local development and tests; the online service always has both.

## What your laptop can and can't do

```mermaid
flowchart TB
    L[Your laptop] -->|yes| R1["Read any data version<br/>(download on demand, ql data pull)"]
    L -->|yes| R2["Run backtests (kept here) and studies<br/>(recorded, run files uploaded once)"]
    L -->|yes| R3["Paper trade on simulated money,<br/>ql paper"]
    L -.->|no| N1["Write tables, features,<br/>result files, roll back"]
    L -.->|no| N2["Start the pipeline,<br/>migrate the database"]
    L -.->|no| N3["Judge suspect data"]
```

## I want to …

| I want to … | Can I? | How |
|---|---|---|
| Read the data on my laptop | Yes | Just open it; files download when read. `uv run ql data pull` gets everything for offline work |
| Backtest a strategy | Yes | `uv run ql backtest <name>`: the run folder and `report.html` stay on your laptop; send the report to share it |
| Replace a study's files after uploading | No | Files of a run are written once. Run the study again: a new run |
| Delete one of my studies | No | The member account can't delete. Ask the owner |
| Fix a wrong price or statement | Not directly | Change the code that fetches or cleans it, open a pull request; the pipeline applies it once merged |
| Add a feature | Yes, in code | Write it in `quantlab/features/` and open a pull request. Filling its history into the shared features table needs the owner |
| Have my strategy write a result file every day | Yes, in code | Set `"outputs": {"enabled": true, ...}` in its `config.json` and get it merged to `main` |
| Read daily result files from another program | Yes | `GET <service>/files/results/<strategy>/<date>.json` with the read token |
| See what the data checks flagged | Yes | `uv run ql admin data suspects --kind cap` (or `price`, `split`); `uv run ql admin data blocked` says whether the update is blocked |
| Judge a suspect value or a split | Owner only | `ql admin data review` with `~/.config/quantlab/prod.env`: the member account can't write verdicts |
| Rerun or backfill the pipeline | Owner only | `ql admin job start daily --as-of <day>` needs the master token |
| Run a database migration | Owner only | `ql admin db migrate` with `~/.config/quantlab/prod.env`, before the release that needs it |

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/api/auth.py` | The two tokens: who may call `/tasks` and `/files` |
| `quantlab/api/files.py` | `/files`: what can be read, the write-once `PUT` |
| `quantlab/data/mirror.py` | A laptop's read-only copy: which writes are refused |
| `quantlab/data/sync.py` | `HttpRemote`: the client for `/files` |
| `quantlab/core/settings.py` | Where each token and account comes from (`.env`, `~/.config/quantlab/prod.env`, environment) |
| `sql/043_cloud_backtests.sql`, `sql/040_backtest_curves.sql`, `sql/048_member_no_lab_members.sql` | The member account's grants and revokes |
