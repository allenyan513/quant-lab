# 后台上线：Cloudflare 上一个 Worker，接口还在 Cloud Run

2026-11-22 Allen 定：照 quant-trading 的搭法，但只要**一个** Worker。只有 Allen 一个人用，邮箱加密码登录。

```
浏览器 ──> Cloudflare Worker「quant-lab-console」（web/）
             /console/*   静态页面（web/ 的构建产物）
             /api/*       转发 ──> Cloud Run「api-quant-lab」（带 x-edge-secret）
             其他          404，到不了 Cloud Run
网站后端、GitHub 定时 ──> 直接调 Cloud Run 的 /v1、/tasks（不变）
```

- 浏览器只访问一个域名，登录的 cookie 不用跨域。
- Cloud Run 的镜像里**没有**前端：直接打开 `run.app/console` 会看到"前端还没有构建"，这是预期的。
- 代码：`web/worker/index.ts`（转发和页面）、`web/wrangler.jsonc`（配置）、`quantlab/api/internal/auth.py`（登录）。

## 第一步：上线

| 步 | 在哪 | 做什么 |
|---|---|---|
| 1 | Cloud Run 控制台 → `api-quant-lab` → 修改并部署新的修订版本 → 变量 | 加两个环境变量：`QUANTLAB_ADMIN_EMAIL`（登录邮箱）、`QUANTLAB_ADMIN_PASSWORD`（登录密码，自己定一个长的）。**没配这两个之前页面登录不了**，但也不会变成谁都能看 |
| 2 | Cloudflare | 部署 Worker。两种办法选一种（见下） |
| 3 | `web/wrangler.jsonc` 的 `routes` | 域名 `lab.sweetvaluelab.com`（写在配置里，部署时 Cloudflare 自己建 DNS 记录和证书）。`workers.dev` 的地址关掉了，只有这一个入口 |
| 4 | 浏览器 | 打开域名，用邮箱和密码登录，看到总览 |

部署 Worker 的两种办法：

- **连仓库自动构建（和 quant-trading 一样，推荐）**：Cloudflare 控制台 → Workers 和 Pages → 创建 → 导入仓库 `allenyan513/quant-lab`。
  项目名 `quant-lab-console`（要和 `web/wrangler.jsonc` 的 `name` 一样），根目录 `web`，构建命令 `pnpm build:cf`，
  部署命令 `npx wrangler deploy`，分支 `main`。构建的监视路径填 `web/*`，这样只改 Python 不会重新部署。
- **本机手动**：`pnpm --dir web deploy:cf`（要先 `pnpm --dir web exec wrangler login`）。

## 第二步（以后）：Cloud Run 只认 Cloudflare 过来的后台请求

现在 `run.app/api/*` 也能直接访问（要登录，所以数据是安全的，只是多一个入口）。要关掉：

1. 定一个随机的密钥，放进 Worker：`pnpm --dir web exec wrangler secret put EDGE_SECRET`。
2. 后端加一条规则：`/api/*` 的请求没有这个头就拒绝（代码还没写；`/v1`、`/tasks` 不受影响）。Cloud Run 加同名的环境变量。

## 日常

- 改密码：改 Cloud Run 的 `QUANTLAB_ADMIN_PASSWORD`，部署新修订版本。旧的登录全部失效。
- 连着输错 5 次，15 分钟内不能再试（计数在服务的内存里，换修订版本会清零）。
- 本机照旧：`./scripts/dev.sh`。本机 `.env` 里不配邮箱密码就不用登录。
- 本机想走一遍 Cloudflare 这条路：`pnpm --dir web dev:cf`（先起本机的接口，再把 `ORIGIN` 指过去：
  `pnpm --dir web exec wrangler dev --var ORIGIN:http://127.0.0.1:8010`）。

## 记录

| 日期 | 做了什么 | 结果 |
|---|---|---|
| 2026-11-22 | 本机走了一遍：演示后端 + `wrangler dev` | `/` 跳到登录页；`/v1/…`、`/.env` 在 Worker 就是 404；错密码提示"邮箱或密码不对"；对的密码进总览；cookie 是 HttpOnly |
| 2026-11-22 | 第 2 步：本机 `pnpm --dir web deploy:cf` 部署了 Worker `quant-lab-console`（Claude，Allen 同意） | 地址 `https://quant-lab-console.wsyanligang.workers.dev`。`/` 跳到 `/console/`；页面 200；`/api/overview` 没登录 401；`/v1/…`、`/tasks/…`、`/.env` 都是 404。登录要等后端的新代码上线、Cloud Run 配好邮箱和密码 |
| 2026-11-22 | 第 3 步：绑域名 `lab.sweetvaluelab.com`，关掉 `workers.dev` 的地址 | `https://lab.sweetvaluelab.com/` 跳到 `/console/`，页面 200，`/api/overview` 没登录 401，`/v1/…`、`/.env` 是 404；`workers.dev` 的地址 404 |
