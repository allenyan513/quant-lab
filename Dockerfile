# The quant-lab image: service api-quant-lab (uvicorn: /api, /files, /console, /health, and the daily pipeline's /tasks/…).
# No Cloud Run Job (Allen 2026-11-19); GitHub Actions calls the service on a schedule to run the pipeline.
# The image holds only what is COPYed below (.dockerignore is a whitelist). Every COPY path must be in the include list of
# build-triggers.json; tests/jobs/test_cli.py checks this. The frontend is not in the image: production pages run on a Cloudflare Worker (.claude/rules/deploy.md).
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=0 UV_LINK_MODE=copy \
    PATH=/app/.venv/bin:$PATH PYTHONPATH=/app
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.12.17 /uv /usr/local/bin/uv

# Install only the dependencies first (this layer is rebuilt only when pyproject.toml / uv.lock change); the project itself is not installed: the code is in /app and PYTHONPATH points at it
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project && rm /usr/local/bin/uv

COPY sql/ sql/
COPY AlgorithmImports.py ./
COPY strategies/ strategies/
COPY quantlab/ quantlab/

# A git commit hash can be passed at build time (--build-arg CODE_VERSION=…) and is recorded on every run record. The console's continuous deployment doesn't pass one,
# so it is the default dev, and run records record the Cloud Run revision name instead (quantlab/core/settings.py)
ARG CODE_VERSION=dev
# The data directory is on the instance's local disk (/tmp is writable by anyone), acting as the bucket's cache; the bucket address comes from the service's environment variable QUANTLAB_DATA_ORIGIN
ENV QUANTLAB_CODE_VERSION=$CODE_VERSION QUANTLAB_DATA=/tmp/quantlab-data

# 65534 = nobody
USER 65534:65534
CMD ["sh", "-c", "exec uvicorn quantlab.api.app:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers"]
