# Accounts and permissions

QuantLab has two database accounts, two tokens and two dashboard roles. This page says what each one opens, what you can and can't do from your laptop, and why the shared data is out of your reach on purpose.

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

Your own work is the exception: your backtests and studies are added next to everyone else's, so the whole team sees them on the dashboard. Adding is allowed; changing what is there is not.

## Two database accounts

Both accounts open the same Neon database, `qclab`. There is no separate development database.

| Account | Who has it | What it may do |
|---|---|---|
| `qclab_writer` | The Cloud Run service, and the owner's `~/.config/quantlab/prod.env` | Owns every table: reads, writes, runs migrations |
| `qclab_member` | Every teammate: it is in the `.env` Allen hands out (not in git) | Reads every table except the member list; adds and updates backtest and study records; adds backtest curves. Nothing else |

The member account's write grants, table by table:

| Table | `qclab_member` may | Granted in |
|---|---|---|
| `experiments` (backtests and studies) | `insert`, `update` | `sql/043_cloud_backtests.sql` |
| `backtest_curves` (equity curves for the dashboard) | `insert` | `sql/040_backtest_curves.sql` |
| `lab_members` (the member list: emails, roles) | nothing, not even read | `sql/048_member_no_lab_members.sql` |
| Every other table | read | By hand on the database (see the note) |

No delete, no new tables. A write the account isn't allowed is refused by the database itself, so no code path can get around it; the dashboard turns that refusal into a 403 that says so.

> [!NOTE]
> The member account's read access (and the "tables created later are readable too" default) was set up by hand on the production database; no file in `sql/` creates it. A new migration that teammates must write to adds its own grant, guarded so it also runs in the tests' temporary database, where the role doesn't exist: `if exists (select from pg_roles where rolname = 'qclab_member') then grant … end if`.

## Two tokens

Machines prove who they are with a token in `Authorization: Bearer ...`. The values are never in these pages.

| Token | Who has it | Opens |
|---|---|---|
| `QUANTLAB_API_TOKEN`, the master token | Cloud Scheduler, the owner (`~/.config/quantlab/prod.env`) | `/tasks` (run the pipeline), `/files` (read, and add run files), `/api` (treated as an admin) |
| `QUANTLAB_READ_TOKEN`, the read token | Every teammate: it is in the `.env` Allen hands out | `/files` only: download the data, and add the files of a registered run |

```mermaid
flowchart LR
    M[Master token] --> T["/tasks"]
    M --> F["/files"]
    M --> A["/api"]
    R[Read token] --> F
    J["Sign-in (JWT)"] --> A
```

What `/files` allows with either token (`quantlab/api/files.py`):

- `GET` `CURRENT` and anything under `manifests/`, `core/`, `features/`, `models/`, `runs/`, `results/`, `paper/`, `raw/` (the archived FMP responses, since 2026-12-04).
- `PUT` a file under `runs/<run_id>/`, only if that `run_id` is already registered in `experiments`, at most 30 MB, and **write-once**: the same bytes again are fine (a retried upload), different bytes are a 409.
- Nothing else. Your laptop's client refuses other writes before they are even sent.

A service with neither token configured checks nothing. That is only for local development and tests; the online service always has both.

## Signing in to the dashboard

People use the dashboard with an account, not a token.

```mermaid
sequenceDiagram
    participant B as Browser
    participant N as Neon Auth
    participant C as Cloud Run /api
    participant D as lab_members
    B->>N: Google, or email + password + 6-digit code
    N-->>B: JWT (15 minutes)
    B->>C: GET /api/lab/me (Bearer JWT)
    C->>C: check signature with Neon's public keys
    C->>D: look up the user
    D-->>C: role, disabled (added as member on first visit)
    C-->>B: who you are, your permissions
```

- **Neon Auth** (managed Better Auth on the same Neon project) handles accounts, passwords and email codes. The service only checks the JWT it issues: signature, issuer, expiry.
- **`lab_members`** is QuantLab's own list. Anyone with a verified email who signs in is added on the first visit as a member; an email in `QUANTLAB_ADMIN_EMAILS` is added as an admin. Admins change roles and disable accounts on the Users page (`/dashboard/users`).
- **Roles are sets of permissions** (`ROLES` in `quantlab/api/identity.py`). Endpoints ask for a permission, never a role:

| Role | Permissions | Can |
|---|---|---|
| member | `read` | See every page of the dashboard |
| admin | `read`, `write`, `users` | Also record review verdicts and close data issues (`write`), and change roles or disable accounts (`users`) |

Every `/api` endpoint checks the caller: no credentials is a 401, not verified or disabled is a 403, and a write without the `write` permission is a 403. A test calls every endpoint without credentials, so a new endpoint can't forget the check.

### On your laptop

Your local dashboard (`./scripts/dev.sh`) signs in with the same account, because your `.env` carries the Neon Auth address. But it connects to the database as `qclab_member`, which can't read `lab_members`. So locally everyone is a read-only member: the dashboard knows your email, not your role, and the Users page isn't there.

With nothing configured at all (`QUANTLAB_ENV_FILE=`: the tests and the fake-data server), the service runs **open**: no sign-in, everyone is an admin, and the dashboard shows an "Open" banner. A local `./scripts/dev.sh` started with your `.env` but without `QUANTLAB_NEON_AUTH_URL` runs open too, to look at pages on real data without signing in; its database account is still the read-only `qclab_member`, so writes are refused. The production site always signs in.

## What your laptop can and can't do

```mermaid
flowchart TB
    L[Your laptop] -->|yes| R1["Read any data version<br/>(download on demand, ql data pull)"]
    L -->|yes| R2["Run backtests and studies,<br/>record them, upload run files once"]
    L -->|yes| R3["Run the dashboard locally,<br/>read-only"]
    L -.->|no| N1["Write tables, features,<br/>result files, roll back"]
    L -.->|no| N2["Start the pipeline,<br/>migrate the database"]
    L -.->|no| N3["Judge data, change roles,<br/>see the member list"]
```

## I want to …

| I want to … | Can I? | How |
|---|---|---|
| Read the data on my laptop | Yes | Just open it; files download when read. `uv run ql data pull` gets everything for offline work |
| Backtest a strategy and show it to the team | Yes | `uv run ql backtest <name>`: it records the run in `experiments` and uploads its files |
| Replace a run's files after uploading | No | Files of a run are written once. Run the backtest again: a new run |
| Delete one of my backtests | No | The member account can't delete. Ask the owner |
| Fix a wrong price or statement | Not directly | Change the code that fetches or cleans it, open a pull request; the pipeline applies it once merged |
| Add a feature | Yes, in code | Write it in `quantlab/features/` and open a pull request. Filling its history into the shared features table needs the owner |
| Have my strategy write a result file every day | Yes, in code | Set `"outputs": {"enabled": true, ...}` in its `config.json` and get it merged to `main` |
| Read daily result files from another program | Yes | `GET <service>/files/results/<strategy>/<date>.json` with the read token |
| Use the online dashboard | Yes | Sign in with Google, or an email you verify; you join as a member |
| Judge a suspect value or a split | Admins only | Online dashboard, Data → Review |
| Change someone's role | Admins only | Online dashboard, Users |
| See who is in the lab | Admins only | Online dashboard, Users |
| Rerun or backfill the pipeline | Owner only | `ql admin job start daily --as-of <day>` needs the master token |
| Run a database migration | Owner only | `ql admin db migrate` with `~/.config/quantlab/prod.env`, before the release that needs it |

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/api/auth.py` | The two tokens: who may call `/tasks` and `/files` |
| `quantlab/api/files.py` | `/files`: what can be read, the write-once `PUT` |
| `quantlab/api/identity.py` | Sign-in: JWT checks, `lab_members`, `ROLES`, open mode |
| `quantlab/data/mirror.py` | A laptop's read-only copy: which writes are refused |
| `quantlab/data/sync.py` | `HttpRemote`: the client for `/files` |
| `quantlab/core/settings.py` | Where each token and account comes from (`.env`, `~/.config/quantlab/prod.env`, environment) |
| `sql/043_cloud_backtests.sql`, `sql/040_backtest_curves.sql`, `sql/048_member_no_lab_members.sql` | The member account's grants and revokes |
| `tests/web/test_identity.py` | Every endpoint needs credentials; every write needs the permission |
| `tests/web/test_member_role.py` | The member account can read pages but not write |
