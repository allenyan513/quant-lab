# quant-lab 的镜像：服务 api-quant-lab（uvicorn：/v1、/console、/health，和每日流水线的 /tasks/…）。
# 不用 Cloud Run Job（Allen 2026-11-19），流水线由 GitHub Actions 定时调服务。
# 镜像里只有下面 COPY 的这些（.dockerignore 是白名单）。COPY 的路径都要写进 build-triggers.json 的 include，
# tests/jobs/test_cli.py 会查。前端不在镜像里：线上的页面在 Cloudflare 的 Worker 上（.claude/rules/deploy.md）。
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=0 UV_LINK_MODE=copy \
    PATH=/app/.venv/bin:$PATH PYTHONPATH=/app
WORKDIR /app
COPY --from=ghcr.io/astral-sh/uv:0.12.17 /uv /usr/local/bin/uv

# 先只装依赖（这一层只在 pyproject.toml / uv.lock 变了时才重建），项目本身不装：代码就在 /app，PYTHONPATH 指着它
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project && rm /usr/local/bin/uv

COPY sql/ sql/
COPY AlgorithmImports.py ./
COPY strategies/ strategies/
COPY quantlab/ quantlab/

# 构建时可以传入 git 提交号（--build-arg CODE_VERSION=…），记在每条运行记录上。控制台的持续部署不传，
# 这时是默认值 dev，运行记录改记 Cloud Run 的修订版本名（quantlab/core/settings.py）
ARG CODE_VERSION=dev
ENV QUANTLAB_CODE_VERSION=$CODE_VERSION QUANTLAB_DATA=/data

# 65534 = nobody。挂载的桶要用同样的 uid / gid（.claude/rules/deploy.md 里卷的装载选项），否则写不了
USER 65534:65534
CMD ["sh", "-c", "exec uvicorn quantlab.api.app:app --host 0.0.0.0 --port ${PORT:-8080} --proxy-headers"]
