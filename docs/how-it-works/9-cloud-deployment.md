# Deploying to Google Cloud (optional)

QuantLab runs on your laptop, with your own FMP key, and needs nothing else. This page is for when you also want it to run by itself every weekday in the cloud and serve its daily result files to other programs. That part is optional: its code is in `quantlab/cloud/` and it installs separately.

## What the cloud part adds

```mermaid
flowchart LR
    S[Cloud Scheduler<br/>weekdays after the close] -->|/tasks/daily/start| R[Cloud Run service<br/>quantlab.cloud.app]
    R -->|update, check, features, result files| B[("Bucket<br/>the master copy")]
    O[Your other programs] -->|"/files/results/… (read token)"| R
    L[Your laptop<br/>QUANTLAB_MODE=cloud] <-->|cache| B
```

- **A bucket as the master copy.** In cloud mode (`QUANTLAB_MODE=cloud` with `QUANTLAB_DATA_ORIGIN=gs://<bucket>`), the local data directory becomes a cache of the bucket (`quantlab/data/mirror.py`): files are downloaded when read, and a commit pushes the new files first and then switches the bucket's `CURRENT`. The pipeline lock is an object in the bucket with a heartbeat (`quantlab/data/lock.py`), so a laptop and the service never write at once.
- **A service that runs the pipeline on a schedule.** `/tasks/daily` runs the same daily pipeline as `ql admin job daily` ([The daily pipeline](4-daily-pipeline.md)); Cloud Scheduler calls it every 30 minutes after the close, and finished steps are skipped.
- **A read-only door for the result files.** `/files` serves only `results/<strategy>/<date>.json`, with a token. Nothing else in the data directory can be read through it: the tables are FMP's data, which QuantLab does not pass on.

There is no database. Run records, check results, issues to review and review verdicts are small files beside the data (`jobs/runs/`, `jobs/checks/`, `jobs/issues.json`, `reviews.csv`; `quantlab/data/notes.py`), and they live in the bucket like the rest.

## Install it

```bash
uv sync --extra cloud
```

That adds `google-cloud-storage`. Nothing outside `quantlab/cloud/` imports it (`tests/test_cloud_optional.py` checks; `fastapi` and `uvicorn`, which the service also uses, are base dependencies since a node has its own API), so without the extra every other command works; only a `gs://` address asks you to install it.

## Settings

| Name | What it is |
|---|---|
| `QUANTLAB_MODE` | `cloud`. The image sets it (`Dockerfile`); on a laptop that works on the bucket, put it in `.env`. Left out = `local`, a laptop with its own data |
| `QUANTLAB_DATA_ORIGIN` | `gs://<bucket>[/<prefix>]`, the master copy. Required in cloud mode, refused in local mode |
| `QUANTLAB_API_TOKEN` | The service's master token: `/tasks` and `/files`. Not set = no check (local use only) |
| `QUANTLAB_READ_TOKEN` | A token that opens `/files` only, for the programs that read the result files |
| `QUANTLAB_FMP_API_KEY` | Your FMP key, as on a laptop |

What each setting is and where it is read: the docstring of `quantlab/core/settings.py`. The bucket is reached with the machine's Google credentials (on Cloud Run, the service's own account; on a laptop, `gcloud auth login`).

## Run the service

The repository's `Dockerfile` builds the image: it installs the `cloud` extra, sets `QUANTLAB_MODE=cloud` and starts `uvicorn quantlab.cloud.app:app`. On Cloud Run give it at least 2 CPUs and 8 GiB, a request timeout of 3600 seconds (`/tasks/daily` is synchronous), and the settings above as environment variables. `scripts/scheduler.sh` creates the two Cloud Scheduler jobs (the daily run and the 21:30 deadline check) and the alert emails; the crons are in `quantlab/jobs/schedule.py`.

```mermaid
sequenceDiagram
    participant C as Cloud Scheduler
    participant S as Service
    C->>S: POST /tasks/daily/start
    S->>S: POST /tasks/daily (second request, keeps CPU)
    S-->>C: 202 within ~10 s
    Note over S: update data → checks → features → result files
```

`/tasks/daily/start` answers within seconds and leaves the run in a second request to the same service (`quantlab/cloud/start.py`), because Cloud Scheduler waits at most 30 minutes and a full run takes about 40.

## Read the result files from another program

```bash
curl -H "Authorization: Bearer $QUANTLAB_READ_TOKEN" <service>/files/results/<strategy>/<date>.json
curl -H "Authorization: Bearer $QUANTLAB_READ_TOKEN" "<service>/files?prefix=results/<strategy>/"
```

The first returns one day's file (its format: [Daily outputs](../tutorials/5-daily-outputs.md)); the second lists the files of a strategy. Anything outside `results/` is a 404, and nothing can be written.

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/cloud/gcs.py` | The bucket as a master copy: conditional writes, the `CURRENT` swap |
| `quantlab/cloud/app.py` | The service: `/tasks`, `/files`, `/health` |
| `quantlab/cloud/tasks.py` | `/tasks/...`: the daily pipeline, the deadline check, rollback |
| `quantlab/cloud/files.py` | `/files`: the result files, read-only |
| `quantlab/cloud/auth.py` | The two tokens |
| `quantlab/data/mirror.py` | The local data directory as a cache of the master copy |
| `quantlab/data/lock.py` | The pipeline lock: a file lock locally, an object with a heartbeat in a bucket |
