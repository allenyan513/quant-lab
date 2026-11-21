#!/usr/bin/env bash
# 本地开发：一条命令同时起 API（ql web）和前端（Vite，改了代码页面会自动刷新）。
#
#   ./scripts/dev.sh                            # 页面 http://localhost:5173/console/，API 在 8010
#   API_PORT=8011 WEB_PORT=5174 ./scripts/dev.sh
#
# 数据库：先读 ~/.quantlab/dev.env（指向 Neon 的 dev 分支），没有这个文件就用 .env 里的
# （.env 由 quantlab/core/settings.py 读；dev.env 里 export 的变量优先于 .env）。
# Ctrl-C 两个一起停。
# 只用控制台、不改前端的话，`uv run ql web` 一个进程就够了（页面是构建好的版本）。
set -euo pipefail

cd "$(dirname "$0")/.."
API_PORT="${API_PORT:-8010}"
WEB_PORT="${WEB_PORT:-5173}"
DEV_ENV="${DEV_ENV:-$HOME/.quantlab/dev.env}"

for port in "$API_PORT" "$WEB_PORT"; do
  if lsof -ti "tcp:$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "端口 $port 已经被占用，先停掉占用它的进程，或者换一个端口（API_PORT / WEB_PORT）" >&2
    exit 1
  fi
done

if [[ -f "$DEV_ENV" ]]; then
  # shellcheck disable=SC1090
  source "$DEV_ENV"
  echo "数据库：用 $DEV_ENV 里的设置"
else
  echo "没有 $DEV_ENV，数据库用 .env 里的设置"
fi

[[ -d web/node_modules ]] || pnpm --dir web install

uv run ql web --port "$API_PORT" &
api=$!
trap 'kill "$api" 2>/dev/null || true; wait "$api" 2>/dev/null || true' EXIT
trap 'exit 130' INT TERM

# 等 API 起来再起前端；API 起不来就直接停
for _ in $(seq 60); do
  if ! kill -0 "$api" 2>/dev/null; then
    echo "API 没起来，看上面的报错" >&2
    exit 1
  fi
  curl -sf "http://127.0.0.1:$API_PORT/health" >/dev/null && break
  sleep 0.5
done

echo "页面：http://localhost:$WEB_PORT/console/    API：http://localhost:$API_PORT"
QUANTLAB_API_PORT="$API_PORT" pnpm --dir web dev --port "$WEB_PORT" --strictPort
