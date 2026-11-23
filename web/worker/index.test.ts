import { describe, expect, it } from "vitest";
import { handle, type Env } from "./index";

const FILES: Record<string, string> = { "/console/": "<html>首页</html>", "/console/assets/app.js": "js" };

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

describe("后台的 Worker", () => {
  it("/api 转发到 Cloud Run：路径、查询、令牌、请求体都带过去", async () => {
    const o = origin();
    const req = new Request("https://lab.example/api/models/v5/primary?x=1", {
      method: "POST",
      headers: { authorization: "Bearer tok", "cf-connecting-ip": "1.2.3.4", "content-type": "application/json" },
      body: '{"confirm":"v5"}',
    });
    const res = await handle(req, env(), o.fetcher);
    expect(o.calls[0].url).toBe("https://origin.example/api/models/v5/primary?x=1");
    const h = new Headers(o.calls[0].init.headers);
    expect(h.get("authorization")).toBe("Bearer tok");
    expect(h.has("cf-connecting-ip")).toBe(false);
    expect(new TextDecoder().decode(o.calls[0].init.body as ArrayBuffer)).toBe('{"confirm":"v5"}');
    expect(o.calls[0].init.redirect).toBe("manual");
    expect(res.status).toBe(200);
    expect(res.headers.get("cache-control")).toBe("no-store");
  });

  it("后端连不上：503，前端认得出是暂时不可用", async () => {
    const down = (async () => {
      throw new Error("连不上");
    }) as unknown as typeof fetch;
    const res = await handle(new Request("https://lab.example/api/me"), env(), down);
    expect(res.status).toBe(503);
    expect(await res.json()).toMatchObject({ unavailable: true });
  });

  it("页面：有文件就给文件；单页应用的路径给首页；带哈希的文件不存在是 404", async () => {
    const o = origin();
    expect(await (await handle(new Request("https://lab.example/console/assets/app.js"), env(), o.fetcher)).text()).toBe("js");
    const deep = await handle(new Request("https://lab.example/console/grades/2026-11-24"), env(), o.fetcher);
    expect(deep.status).toBe(200);
    expect(await deep.text()).toContain("首页");
    expect(deep.headers.get("cache-control")).toBe("no-cache");
    expect((await handle(new Request("https://lab.example/console/assets/old.js"), env(), o.fetcher)).status).toBe(404);
    expect(o.calls).toHaveLength(0);
  });

  it("/ 跳到 /console/；别的路径（/v1、/tasks、扫描器）在边缘就是 404，到不了后端", async () => {
    const o = origin();
    const root = await handle(new Request("https://lab.example/"), env(), o.fetcher);
    expect(root.status).toBe(302);
    expect(root.headers.get("location")).toBe("https://lab.example/console/");
    for (const p of ["/v1/grades/latest", "/tasks/daily", "/.env", "/apiary", "/health"]) {
      expect((await handle(new Request(`https://lab.example${p}`, { method: "POST" }), env(), o.fetcher)).status).toBe(404);
    }
    expect(o.calls).toHaveLength(0);
  });
});
