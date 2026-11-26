/** 后台在 Cloudflare 上的入口（一个 Worker，Allen 2026-11-22 定）。照 quant-trading 的搭法精简：
 *  页面是这个 Worker 的静态资源，接口还在 Cloud Run。浏览器带着令牌（Authorization）访问 /api，这里原样转发。
 *
 *    /api/*        转发到 Cloud Run（ORIGIN）。没带令牌的在这里就回 401，不去叫醒 Cloud Run（扫描器）；
 *                  几个只在流水线跑完才变的 GET（EDGE_CACHE）在边缘存 5 分钟，按"地址 + 令牌的哈希"存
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

/** 边缘缓存的那一小块：Cloudflare 的 caches.default，测试里换成假的。 */
export interface EdgeCache {
  match(key: Request): Promise<Response | undefined>;
  put(key: Request, res: Response): Promise<void>;
}

/** 在边缘缓存的接口：结果只在每日流水线跑完才会变（已发布的评级不再变；因子覆盖率流水线才更新）。
 *  判决、角色、运行状态这类点一下就变的不缓存。 */
const EDGE_CACHE = [/^\/api\/grades\/\d{4}-\d{2}-\d{2}\/[^/]+$/, /^\/api\/grades\/compare$/, /^\/api\/tickers\/[^/]+$/, /^\/api\/factors$/];
const EDGE_TTL = 300; // 秒

const CONSOLE = "/console";
const NOT_FOUND = () => new Response("Not found", { status: 404, headers: { "content-type": "text/plain; charset=utf-8" } });

/** 转发时不带过去的请求头：主机名由目标地址决定；Cloudflare 自己加的那些 Cloud Run 用不到。 */
const DROP = ["host", "cf-connecting-ip", "cf-ray", "cf-visitor", "cf-ipcountry", "x-forwarded-proto"];

export async function handle(request: Request, env: Env, fetcher: typeof fetch = fetch, cache?: EdgeCache): Promise<Response> {
  const url = new URL(request.url);
  const path = url.pathname;
  if (path === "/api" || path.startsWith("/api/")) return api(request, url, env, fetcher, cache);
  if (path === "/") return Response.redirect(`${url.origin}${CONSOLE}/`, 302);
  if (path === CONSOLE || path.startsWith(`${CONSOLE}/`)) return page(request, url, env);
  return NOT_FOUND();
}

async function api(request: Request, url: URL, env: Env, fetcher: typeof fetch, cache?: EdgeCache): Promise<Response> {
  const auth = request.headers.get("authorization") ?? "";
  if (!/^Bearer \S+$/.test(auth)) {
    // 后台的接口全都要令牌（Cloud Run 那边也查）。没带的多半是扫描器：在这里回掉，不去叫醒 Cloud Run
    return Response.json({ detail: "Token required" }, { status: 401, headers: { "cache-control": "no-store" } });
  }
  const cacheable = cache && request.method === "GET" && EDGE_CACHE.some((re) => re.test(url.pathname));
  if (!cacheable) return forward(request, url, env, fetcher);
  // 键里带令牌的哈希：令牌不对的请求永远对不上缓存，只能去 Cloud Run 拿 401；令牌本身不进缓存
  const keyUrl = new URL(url.toString());
  keyUrl.searchParams.set("__token", await sha256(auth)); // 放在查询参数里：缓存的键不看 # 后面的部分
  const key = new Request(keyUrl.toString());
  const hit = await cache.match(key);
  if (hit) {
    const out = new Response(hit.body, hit);
    out.headers.set("x-edge-cache", "HIT");
    out.headers.set("cache-control", "no-store");
    return out;
  }
  const res = await forward(request, url, env, fetcher);
  if (res.status === 200) {
    const keep = new Response(res.clone().body, res);
    keep.headers.set("cache-control", `max-age=${EDGE_TTL}`);  // caches.default 按它决定存多久
    await cache.put(key, keep);
  }
  res.headers.set("x-edge-cache", "MISS");
  return res;
}

async function sha256(text: string): Promise<string> {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

async function forward(request: Request, url: URL, env: Env, fetcher: typeof fetch): Promise<Response> {
  if (!env.ORIGIN) return new Response("ORIGIN is not configured", { status: 500 });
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
    return Response.json({ detail: "The backend did not respond (Cloud Run)", unavailable: true }, { status: 503 });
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
  fetch: (request: Request, env: Env) => handle(request, env, fetch, (caches as unknown as { default: EdgeCache }).default),
};
