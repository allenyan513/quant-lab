import { afterEach, describe, expect, it, vi } from "vitest";
import { api, setToken } from "../api/client";
import { AUTH_URL, expOf, forgetJwt, getJwt, safeNext, VERIFIER_PARAM } from "./auth";

/** Build something that looks like a JWT (any signature: the frontend does not verify it, it only reads the expiry). */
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

describe("Neon Auth JWT", () => {
  it("reads the expiry, or null when it can't", () => {
    expect(expOf(fakeJwt(1_900_000_000))).toBe(1_900_000_000);
    expect(expOf("garbage")).toBeNull();
    expect(expOf("a.b.c")).toBeNull();
  });

  it("fetches once from Neon and reuses it until expiry; without a session, doesn't ask again for a minute", async () => {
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
    expect(calls[0][1]?.credentials).toBe("include"); // Neon's cookie goes with this one request only

    forgetJwt();
    let asked = 0;
    const none = async () => (asked++, new Response("", { status: 401 }));
    expect(await getJwt(none as unknown as typeof fetch)).toEqual({ failure: "unauthenticated" });
    expect(await getJwt(none as unknown as typeof fetch)).toEqual({ failure: "unauthenticated" });
    expect(asked).toBe(1);
  });

  it("concurrent requests ask Neon only once", async () => {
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

  it("drops tokens about to expire; unreachable and bad shape are reported separately", async () => {
    const soon = Math.floor(Date.now() / 1000) + 30;
    let n = 0;
    const give = async () => (n++, Response.json({ token: fakeJwt(soon) }));
    await getJwt(give as unknown as typeof fetch);
    await getJwt(give as unknown as typeof fetch);
    expect(n).toBe(2); // less than 60 seconds to expiry: fetch a new one
    forgetJwt();
    expect(await getJwt((async () => { throw new TypeError("offline"); }) as unknown as typeof fetch)).toEqual({ failure: "unreachable" });
    expect(await getJwt((async () => Response.json({ nope: 1 })) as unknown as typeof fetch)).toEqual({ failure: "unexpected_shape" });
  });

  it("API requests carry the JWT without a master token, and the master token when one is stored", async () => {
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

describe("back from Google sign-in", () => {
  it("exchanges the verifier in the URL for a session, then gets the JWT; removes it from the URL and exchanges only once", async () => {
    let href = `http://localhost/login?next=%2Fdashboard&${VERIFIER_PARAM}=v1`;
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
    expect(href).toBe("http://localhost/login?next=%2Fdashboard");
  });
});

describe("where to go after sign-in", () => {
  it("only redirects to /dashboard paths on this site", () => {
    expect(safeNext("/dashboard/strategy/long_12m")).toBe("/dashboard/strategy/long_12m");
    expect(safeNext("/dashboard?x=1")).toBe("/dashboard?x=1");
    expect(safeNext(null)).toBe("/dashboard");
    expect(safeNext("https://evil.example.com/dashboard")).toBe("/dashboard");
    expect(safeNext("//evil.example.com")).toBe("/dashboard");
    expect(safeNext("/dashboardx")).toBe("/dashboard");
    expect(safeNext("/other")).toBe("/dashboard");
  });
});
