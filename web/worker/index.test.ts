import { describe, expect, it } from "vitest";
import { handle, type Env } from "./index";

const FILES: Record<string, string> = { "/": "<html>home</html>", "/assets/app.js": "js", "/favicon.svg": "svg" };

function env(over: Partial<Env> = {}): Env {
  return {
    ORIGIN: "https://origin.example/",
    ASSETS: {
      fetch: async (req: Request) => {
        const body = FILES[new URL(req.url).pathname];
        return body === undefined ? new Response("no", { status: 404 }) : new Response(body, { headers: { "content-type": "text/html" } });
      },
    },
    ...over,
  };
}

function origin() {
  const calls: { url: string; init: RequestInit }[] = [];
  const fetcher = (async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    return new Response('{"ok":true}', { status: 200, headers: { "content-type": "application/json" } });
  }) as unknown as typeof fetch;
  return { calls, fetcher };
}

describe("console Worker", () => {
  it("forwards /api to Cloud Run with path, query, token and body", async () => {
    const o = origin();
    const req = new Request("https://lab.example/api/models/v5/release?x=1", {
      method: "POST",
      headers: { authorization: "Bearer tok", "cf-connecting-ip": "1.2.3.4", "content-type": "application/json" },
      body: '{"confirm":"v5"}',
    });
    const res = await handle(req, env(), o.fetcher);
    expect(o.calls[0].url).toBe("https://origin.example/api/models/v5/release?x=1");
    const h = new Headers(o.calls[0].init.headers);
    expect(h.get("authorization")).toBe("Bearer tok");
    expect(h.has("cf-connecting-ip")).toBe(false);
    expect(new TextDecoder().decode(o.calls[0].init.body as ArrayBuffer)).toBe('{"confirm":"v5"}');
    expect(o.calls[0].init.redirect).toBe("manual");
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
  });

  it("backend unreachable: 503 that the front end reads as temporarily unavailable", async () => {
    const down = (async () => {
      throw new Error("unreachable");
    }) as unknown as typeof fetch;
    const res = await handle(new Request("https://lab.example/api/me", { headers: { authorization: "Bearer tok" } }), env(), down);
    expect(res.status).toBe(503);
    expect(await res.json()).toMatchObject({ unavailable: true });
  });

  it("pages: the site and the dashboard get index.html; files are served as is; missing hashed files are 404", async () => {
    const o = origin();
    expect(await (await handle(new Request("https://lab.example/assets/app.js"), env(), o.fetcher)).text()).toBe("js");
    expect(await (await handle(new Request("https://lab.example/favicon.svg"), env(), o.fetcher)).text()).toBe("svg");
    for (const p of ["/", "/login", "/signup", "/forgot-password", "/reset-password?token=t", "/dashboard", "/dashboard/", "/dashboard/strategy/long_12m", "/docs", "/docs/tutorials/first-strategy"]) {
      const res = await handle(new Request(`https://lab.example${p}`), env(), o.fetcher);
      expect(res.status, p).toBe(200);
      expect(await res.text(), p).toContain("home");
      expect(res.headers.get("cache-control"), p).toBe("no-cache");
    }
    expect((await handle(new Request("https://lab.example/assets/old.js"), env(), o.fetcher)).status).toBe(404);
    expect(o.calls).toHaveLength(0);
  });

  it("the old /console address moves to /dashboard, keeping the path and query", async () => {
    const o = origin();
    const res = await handle(new Request("https://lab.example/console/data/review?kind=cap"), env(), o.fetcher);
    expect(res.status).toBe(301);
    expect(res.headers.get("location")).toBe("https://lab.example/dashboard/data/review?kind=cap");
    expect((await handle(new Request("https://lab.example/console"), env(), o.fetcher)).headers.get("location")).toBe("https://lab.example/dashboard/");
  });

  it("other paths (/v1, /tasks, scanners) are 404 at the edge and never reach the backend", async () => {
    const o = origin();
    for (const p of ["/v1/grades/latest", "/tasks/daily", "/.env", "/apiary", "/health", "/wp-admin/"]) {
      expect((await handle(new Request(`https://lab.example${p}`, { method: "POST" }), env(), o.fetcher)).status, p).toBe(404);
      expect((await handle(new Request(`https://lab.example${p}`), env(), o.fetcher)).status, p).toBe(404);
    }
    expect(o.calls).toHaveLength(0);
  });

  it("/api without a token: 401 at the edge, without waking Cloud Run", async () => {
    const o = origin();
    const variants: HeadersInit[] = [{}, { authorization: "Basic x" }, { authorization: "Bearer " }];
    for (const h of variants) {
      const res = await handle(new Request("https://lab.example/api/.env", { headers: h }), env(), o.fetcher);
      expect(res.status).toBe(401);
    }
    expect(o.calls).toHaveLength(0);
  });

  it("GETs that only change after the pipeline are cached at the edge: same token skips Cloud Run the second time; other tokens, other endpoints and errors are not cached", async () => {
    const o = origin();
    const store = new Map<string, Response>();
    const cache = {
      match: async (k: Request) => store.get(k.url)?.clone(),
      put: async (k: Request, r: Response) => void store.set(k.url, r),
    };
    const get = (path: string, token = "tok") =>
      handle(new Request(`https://lab.example${path}`, { headers: { authorization: `Bearer ${token}` } }), env(), o.fetcher, cache);

    const first = await get("/api/team/strategies/long_12m/results/2026-11-24");
    expect(first.headers.get("x-edge-cache")).toBe("MISS");
    const again = await get("/api/team/strategies/long_12m/results/2026-11-24");
    expect(again.headers.get("x-edge-cache")).toBe("HIT");
    expect(await again.json()).toEqual({ ok: true });
    expect(again.headers.get("cache-control")).toBe("no-store");         // the browser still does not store it
    expect(o.calls).toHaveLength(1);

    expect((await get("/api/team/strategies/long_12m/results/2026-11-24", "other")).headers.get("x-edge-cache")).toBe("MISS"); // different token: different key
    expect([...store.keys()].every((k) => /^[0-9a-f]{64}$/.test(new URL(k).searchParams.get("__token") ?? ""))).toBe(true); // the key holds only the hash of the token
    await get("/api/overview");
    await get("/api/overview");
    expect(o.calls.filter((c) => c.url.endsWith("/api/overview"))).toHaveLength(2);                     // not in the list: not cached

    const failing = (async () => new Response("{}", { status: 401 })) as unknown as typeof fetch;
    const bad = () => handle(new Request("https://lab.example/api/features", { headers: { authorization: "Bearer bad" } }), env(), failing, cache);
    await bad();
    expect((await bad()).headers.get("x-edge-cache")).toBe("MISS");                                       // a 401 is not cached
  });
});
