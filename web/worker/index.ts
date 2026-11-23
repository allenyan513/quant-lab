/** 后台在 Cloudflare 上的入口（一个 Worker，Allen 2026-11-22 定）。照 quant-trading 的搭法精简：
 *  页面是这个 Worker 的静态资源，接口还在 Cloud Run。浏览器带着令牌（Authorization）访问 /api，这里原样转发。
 *
 *    /api/*        转发到 Cloud Run（ORIGIN）
 *    /console/*    静态页面（web/ 的构建产物）；单页应用，找不到的路径返回 index.html
 *    /             跳到 /console/
 *    其他          404，在边缘就挡掉，到不了 Cloud Run（/v1、/tasks 不从这里走）
 *
 *  配置（wrangler.jsonc 的 vars）：
 *    ORIGIN        Cloud Run 服务的地址
 */
export interface Env {
  ORIGIN: string;
  ASSETS: { fetch(request: Request): Promise<Response> };
}

const CONSOLE = "/console";
const NOT_FOUND = () => new Response("没有这个地址", { status: 404, headers: { "content-type": "text/plain; charset=utf-8" } });

/** 转发时不带过去的请求头：主机名由目标地址决定；Cloudflare 自己加的那些 Cloud Run 用不到。 */
const DROP = ["host", "cf-connecting-ip", "cf-ray", "cf-visitor", "cf-ipcountry", "x-forwarded-proto"];

export async function handle(request: Request, env: Env, fetcher: typeof fetch = fetch): Promise<Response> {
  const url = new URL(request.url);
  const path = url.pathname;
  if (path === "/api" || path.startsWith("/api/")) return forward(request, url, env, fetcher);
  if (path === "/") return Response.redirect(`${url.origin}${CONSOLE}/`, 302);
  if (path === CONSOLE || path.startsWith(`${CONSOLE}/`)) return page(request, url, env);
  return NOT_FOUND();
}

async function forward(request: Request, url: URL, env: Env, fetcher: typeof fetch): Promise<Response> {
  if (!env.ORIGIN) return new Response("没有配置 ORIGIN", { status: 500 });
  const headers = new Headers(request.headers);
  for (const name of DROP) headers.delete(name);
  const target = env.ORIGIN.replace(/\/$/, "") + url.pathname + url.search;
  const body = request.method === "GET" || request.method === "HEAD" ? undefined : await request.arrayBuffer();
  try {
    const res = await fetcher(target, { method: request.method, headers, body, redirect: "manual" });
    const out = new Response(res.body, res);          // 状态、响应头原样带回
    out.headers.set("cache-control", "no-store");     // 后台的数据不在边缘和浏览器里缓存
    return out;
  } catch {
    return Response.json({ detail: "后端没有响应（Cloud Run）", unavailable: true }, { status: 503 });
  }
}

async function page(request: Request, url: URL, env: Env): Promise<Response> {
  if (request.method !== "GET" && request.method !== "HEAD") return NOT_FOUND();
  const res = await env.ASSETS.fetch(request);
  if (res.status !== 404) return res;
  if (url.pathname.startsWith(`${CONSOLE}/assets/`)) return NOT_FOUND();     // 带哈希的文件不存在：真的 404
  const index = await env.ASSETS.fetch(new Request(`${url.origin}${CONSOLE}/`, { headers: request.headers }));
  const out = new Response(index.body, index);
  out.headers.set("cache-control", "no-cache");
  return out;
}

export default {
  fetch: (request: Request, env: Env) => handle(request, env),
};
