#!/usr/bin/env bash
# 本地开发：一条命令同时起 API（ql web）和前端（Vite，改了代码页面会自动刷新）。
#
#   ./scripts/dev.sh                            # 页面 http://localhost:5173/console/，API 在 8010
#   API_PORT=8011 WEB_PORT=5174 ./scripts/dev.sh
#
# 数据库：用 .env 里的（quantlab/core/settings.py 读）。2026-11-22 起只有线上这一个库，不再用 dev 库：
# 本机的后台看到的就是线上的数据，**在页面上做的写操作（发布版本、重跑）会真的作用到线上**。
# Ctrl-C 两个一起停。
# 只用控制台、不改前端的话，`uv run ql web` 一个进程就够了（页面是构建好的版本）。
set -euo pipefail

cd "$(dirname "$0")/.."
API_PORT="${API_PORT:-8010}"
WEB_PORT="${WEB_PORT:-5173}"

for port in "$API_PORT" "$WEB_PORT"; do
  if lsof -ti "tcp:$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "端口 $port 已经被占用，先停掉占用它的进程，或者换一个端口（API_PORT / WEB_PORT）" >&2
    exit 1
  fi
done

echo "数据库：用 .env 里的设置（线上库）。页面上的写操作会作用到线上"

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
