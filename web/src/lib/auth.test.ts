import { afterEach, describe, expect, it, vi } from "vitest";
import { api, setToken } from "../api/client";
import { safeNext } from "../pages/Login";
import { AUTH_URL, expOf, forgetJwt, getJwt, VERIFIER_PARAM } from "./auth";

/** 造一张 JWT 的样子（签名随便填：前端不验签，只读过期时间）。 */
function fakeJwt(exp: number): string {
  const b64 = (o: object) => btoa(JSON.stringify(o)).replace(/=+$/, "").replace(/\+/g, "-").replace(/\//g, "_");
  return `${b64({ alg: "EdDSA" })}.${b64({ sub: "u1", exp })}.sig`;
}

function memoryStorage() {
  const store: Record<string, string> = {};
  vi.stubGlobal("localStorage", {
    getItem: (k: string) => store[k] ?? null,
    setItem: (k: string, v: string) => (store[k] = v),
    removeItem: (k: string) => delete store[k],
  });
}

afterEach(() => {
  forgetJwt();
  vi.unstubAllGlobals();
});

describe("Neon Auth 的 JWT", () => {
  it("读得出过期时间，读不出就是 null", () => {
    expect(expOf(fakeJwt(1_900_000_000))).toBe(1_900_000_000);
    expect(expOf("乱码")).toBeNull();
    expect(expOf("a.b.c")).toBeNull();
  });

  it("从 Neon 取一次，过期前重复用；没有会话一分钟内不再问", async () => {
    const calls: [string, RequestInit | undefined][] = [];
    const exp = Math.floor(Date.now() / 1000) + 900;
    const ok = async (url: string, init?: RequestInit) => {
      calls.push([url, init]);
      return Response.json({ token: fakeJwt(exp) });
    };
    expect(await getJwt(ok as typeof fetch)).toEqual({ token: fakeJwt(exp) });
    expect(await getJwt(ok as typeof fetch)).toEqual({ token: fakeJwt(exp) });
    expect(calls).toHaveLength(1);
    expect(calls[0][0]).toBe(`${AUTH_URL}/token`);
    expect(calls[0][1]?.credentials).toBe("include"); // Neon 的 cookie 只跟着这一个请求

    forgetJwt();
    let asked = 0;
    const none = async () => (asked++, new Response("", { status: 401 }));
    expect(await getJwt(none as unknown as typeof fetch)).toEqual({ failure: "unauthenticated" });
    expect(await getJwt(none as unknown as typeof fetch)).toEqual({ failure: "unauthenticated" });
    expect(asked).toBe(1);
  });

  it("同时来的请求只问 Neon 一次", async () => {
    let asked = 0;
    const slow = async () => {
      asked++;
      await new Promise((r) => setTimeout(r, 5));
      return new Response("", { status: 401 });
    };
    const all = await Promise.all(Array.from({ length: 10 }, () => getJwt(slow as unknown as typeof fetch)));
    expect(asked).toBe(1);
    expect(all.every((r) => "failure" in r && r.failure === "unauthenticated")).toBe(true);
  });

  it("快过期的不再用，连不上、形状不对分开说", async () => {
    const soon = Math.floor(Date.now() / 1000) + 30;
    let n = 0;
    const give = async () => (n++, Response.json({ token: fakeJwt(soon) }));
    await getJwt(give as unknown as typeof fetch);
    await getJwt(give as unknown as typeof fetch);
    expect(n).toBe(2); // 离过期不到 60 秒：再取一张
    forgetJwt();
    expect(await getJwt((async () => { throw new TypeError("offline"); }) as unknown as typeof fetch)).toEqual({ failure: "unreachable" });
    expect(await getJwt((async () => Response.json({ nope: 1 })) as unknown as typeof fetch)).toEqual({ failure: "unexpected_shape" });
  });

  it("没存主令牌时，接口请求带 JWT；存了主令牌就带主令牌", async () => {
    memoryStorage();
    const exp = Math.floor(Date.now() / 1000) + 900;
    const seen: string[] = [];
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (url.startsWith(AUTH_URL)) return Response.json({ token: fakeJwt(exp) });
      seen.push((init?.headers as Record<string, string>).Authorization);
      return Response.json({});
    });
    await api("/overview");
    setToken("main-token");
    await api("/overview");
    setToken(null);
    expect(seen).toEqual([`Bearer ${fakeJwt(exp)}`, "Bearer main-token"]);
  });
});

describe("谷歌登录回来", () => {
  it("先拿地址栏上的 verifier 换会话，再取 JWT；用过就从地址栏拿掉，只换一次", async () => {
    let href = `http://localhost/console/login?next=%2Fconsole&${VERIFIER_PARAM}=v1`;
    vi.stubGlobal("location", { get href() { return href; } });
    vi.stubGlobal("history", { state: null, replaceState: (_s: unknown, _t: string, url: string) => (href = url) });
    const calls: string[] = [];
    const exp = Math.floor(Date.now() / 1000) + 900;
    const fetcher = async (url: string) => {
      calls.push(url);
      return url.includes("/get-session") ? Response.json({}) : Response.json({ token: fakeJwt(exp) });
    };
    const [a, b] = await Promise.all([getJwt(fetcher as typeof fetch), getJwt(fetcher as typeof fetch)]);
    expect("token" in a && "token" in b).toBe(true);
    expect(calls.filter((u) => u.includes("/get-session"))).toEqual([`${AUTH_URL}/get-session?${VERIFIER_PARAM}=v1`]);
    expect(href).toBe("http://localhost/console/login?next=%2Fconsole");
  });
});

describe("登录完跳哪里", () => {
  it("只跳站内的 /console 地址", () => {
    expect(safeNext("/console/s/grades")).toBe("/console/s/grades");
    expect(safeNext(null)).toBe("/console");
    expect(safeNext("https://evil.example.com/console")).toBe("/console");
    expect(safeNext("//evil.example.com")).toBe("/console");
    expect(safeNext("/other")).toBe("/console");
  });
});
