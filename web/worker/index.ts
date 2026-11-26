/** Entry of the console on Cloudflare (one Worker, decided by Allen 2026-11-22). A slimmed-down copy of quant-trading's setup:
 * pages are static assets of this Worker, the API stays on Cloud Run. The browser sends the token (Authorization) to /api, and it is forwarded as is.
 *
 *   /api/*        forwarded to Cloud Run (ORIGIN). Requests without a token get 401 right here, so scanners do not wake Cloud Run;
 *                 a few GETs that only change after the pipeline finishes (EDGE_CACHE) are cached at the edge for 5 minutes, keyed by "address + hash of the token"
 *   /console/*    static pages (build output of web/); single-page app, unknown paths return index.html
 *   /             redirects to /console/
 *   anything else 404, blocked at the edge and never reaching Cloud Run (/v1 and /tasks do not go through here)
 *
 * Config (vars in wrangler.jsonc):
 *   ORIGIN        address of the Cloud Run service
 */
export interface Env {
  ORIGIN: string;
  ASSETS: { fetch(request: Request): Promise<Response> };
}

/** The small edge cache: Cloudflare's caches.default, replaced by a fake in tests. */
export interface EdgeCache {
  match(key: Request): Promise<Response | undefined>;
  put(key: Request, res: Response): Promise<void>;
}

/** APIs cached at the edge: results change only when the daily pipeline finishes (published grades never change; factor coverage is only updated by the pipeline).
 * Things that change on a click (verdicts, roles, run status) are not cached. */
const EDGE_CACHE = [/^\/api\/grades\/\d{4}-\d{2}-\d{2}\/[^/]+$/, /^\/api\/grades\/compare$/, /^\/api\/tickers\/[^/]+$/, /^\/api\/factors$/];
const EDGE_TTL = 300; // seconds

const CONSOLE = "/console";
const NOT_FOUND = () => new Response("Not found", { status: 404, headers: { "content-type": "text/plain; charset=utf-8" } });

/** Request headers not passed on when forwarding: the host name is set by the target address; the ones Cloudflare adds itself are of no use to Cloud Run. */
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
    // every console API needs a token (Cloud Run checks too). Those without one are mostly scanners: answer here, do not wake Cloud Run
    return Response.json({ detail: "Token required" }, { status: 401, headers: { "cache-control": "no-store" } });
  }
  const cacheable = cache && request.method === "GET" && EDGE_CACHE.some((re) => re.test(url.pathname));
  if (!cacheable) return forward(request, url, env, fetcher);
  // the key carries the hash of the token: a request with a wrong token never matches the cache and can only get a 401 from Cloud Run; the token itself never enters the cache
  const keyUrl = new URL(url.toString());
  keyUrl.searchParams.set("__token", await sha256(auth)); // put in a query parameter: the cache key ignores the part after #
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
    keep.headers.set("cache-control", `max-age=${EDGE_TTL}`);  // caches.default uses it to decide how long to store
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
    const out = new Response(res.body, res);          // status and headers are carried back as is
    out.headers.set("cache-control", "no-store");     // console data is cached neither at the edge nor in the browser
    return out;
  } catch {
    return Response.json({ detail: "The backend did not respond (Cloud Run)", unavailable: true }, { status: 503 });
  }
}

async function page(request: Request, url: URL, env: Env): Promise<Response> {
  if (request.method !== "GET" && request.method !== "HEAD") return NOT_FOUND();
  const res = await env.ASSETS.fetch(request);
  if (res.status !== 404) return res;
  if (url.pathname.startsWith(`${CONSOLE}/assets/`)) return NOT_FOUND();     // a hashed file does not exist: a real 404
  const index = await env.ASSETS.fetch(new Request(`${url.origin}${CONSOLE}/`, { headers: request.headers }));
  const out = new Response(index.body, index);
  out.headers.set("cache-control", "no-cache");
  return out;
}

export default {
  fetch: (request: Request, env: Env) => handle(request, env, fetch, (caches as unknown as { default: EdgeCache }).default),
};
