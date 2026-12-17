# The QuantLab image: service api-quant-lab (uvicorn: /files, /health, and the daily pipeline's /tasks/…), the optional cloud part (quantlab/cloud/).
# No Cloud Run Job (Allen 2026-11-19); Cloud Scheduler calls the service on a schedule to run the pipeline (scripts/scheduler.sh, since 2026-11-27).
# The image holds only what is COPYed below (.dockerignore is a whitelist). There is no frontend (the website was removed on 2026-12-07).
# Two stages (2026-11-27): the build stage installs the dependencies and compiles every .py to .pyc; the final image gets only the result.
# Before, the image had no .pyc at all (UV_COMPILE_BYTECODE=0 + PYTHONDONTWRITEBYTECODE=1, and user nobody can't write them), so every cold start
# compiled pandas, fastapi and our code again, and it carried uv's download cache (385 MB) and the uv binary. Measured locally at 2 CPUs:
# image 309 -> 188 MB compressed, importing the app 1.3 -> 0.6 s.
FROM python:3.12-slim AS build
ENV UV_COMPILE_BYTECODE=1 UV_NO_CACHE=1 UV_LINK_MODE=copy
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.12.17 /uv /usr/local/bin/uv

# Install only the dependencies first (this layer is rebuilt only when pyproject.toml / uv.lock change); the project itself is not installed: the code is in /app and PYTHONPATH points at it
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --extra cloud --no-install-project

COPY strategies/ strategies/
COPY quantlab/ quantlab/
RUN .venv/bin/python -m compileall -q quantlab strategies

# The final image: the same Python as the build stage (the .pyc are tied to it), no uv, no cache. COPY keeps file times, so the .pyc stay valid
FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PATH=/app/.venv/bin:$PATH PYTHONPATH=/app
WORKDIR /app
COPY --from=build /app /app

# A git commit hash can be passed at build time (--build-arg CODE_VERSION=…) and is recorded on every run record. The console's continuous deployment doesn't pass one,
# so it is the default dev, and run records record the Cloud Run revision name instead (quantlab/core/settings.py)
ARG CODE_VERSION=dev
# This image is only the cloud deployment: QUANTLAB_MODE=cloud (quantlab/core/settings.py), so the service never runs as a laptop would.
# The data directory is on the instance's local disk (/tmp is writable by anyone), acting as the bucket's cache; the bucket address comes from the
# service's environment variable QUANTLAB_DATA_ORIGIN, and cloud mode refuses to start without it
ENV QUANTLAB_CODE_VERSION=$CODE_VERSION QUANTLAB_DATA=/tmp/quantlab-data QUANTLAB_MODE=cloud

# 65534 = nobody
USER 65534:65534
CMD ["sh", "-c", "exec uvicorn quantlab.cloud.app:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers"]
