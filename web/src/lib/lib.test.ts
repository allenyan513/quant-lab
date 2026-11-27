import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, errorText, getToken, post, qs, setToken } from "../api/client";
import { toCsv } from "./csv";
import { day, duration, int, money, num, pct, signed, time } from "./format";
import { GRADE_LINE, resultState, runState, stepName } from "./status";

describe("format", () => {
  it("dates and times", () => {
    expect(day("2025-01-02T12:00:00-05:00")).toBe("2025-01-02");
    expect(day(null)).toBe("—");
    expect(time("2025-01-02T04:40:40Z")).toBe("2025-01-01 23:40");          // US Eastern
    expect(time("2025-07-02T04:40:40Z")).toBe("2025-07-02 00:40");          // daylight saving time
    expect(time(null)).toBe("—");
  });
  it("numbers", () => {
    expect(num(1234.567)).toBe("1,234.57");
    expect(num(null)).toBe("—");
    expect(int(2700.4)).toBe("2,700");
    expect(signed(1.5)).toBe("+1.50");
    expect(signed(-0.25)).toBe("-0.25");
    expect(signed(0)).toBe("0.00");
    expect(pct(0.2329)).toBe("23.3%");
    expect(money(2_003_235_662)).toBe("$2.00B");
    expect(money(350_000_000)).toBe("$350.0M");
    expect(money(1.2e12)).toBe("$1.20T");
  });
  it("elapsed time", () => {
    expect(duration("2025-01-01T12:00:00Z", "2025-01-01T12:03:20Z")).toBe("3m 20s");
    expect(duration("2025-01-01T12:00:00Z", "2025-01-01T12:00:40Z")).toBe("40s");
    expect(duration("2025-01-01T12:00:00Z", null)).toBe("—");
  });
  it("CSV", () => {
    expect(toCsv([{ a: "x,y", b: null, c: 'say "hi"' }], ["a", "b", "c"])).toBe('a,b,c\n"x,y",,"say ""hi"""');
  });
});

describe("states", () => {
  it("ruler bucket lines use Terminal tokens: solid at the ends, dashed for the two lighter buckets", () => {
    expect(GRADE_LINE.S).toEqual({ token: "--up" });
    expect(GRADE_LINE.A).toEqual({ token: "--up", dashed: true });
    expect(GRADE_LINE.D).toEqual({ token: "--down" });
  });
  it("state labels", () => {
    expect(runState("succeeded")).toEqual({ text: "Succeeded", tone: "up" });
    expect(runState("running").tone).toBe("accent");
    expect(runState("failed", "data_not_ready").text).toBe("Failed: data not ready");
    expect(runState("failed", "something_new").text).toBe("Failed: something_new");
    expect(resultState("written")).toEqual({ text: "Written", tone: "up" });
    expect(resultState("missing").tone).toBe("warn");
    expect(resultState("failed:timeout").text).toBe("Failed: timeout");
    expect(resultState("failed").text).toBe("Failed");
    expect(stepName("data")).toBe("Data update");
    expect(stepName("long_12m")).toBe("long_12m");
  });
});

describe("client", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("errors become readable text", () => {
    expect(errorText(0, null)).toContain("Can't reach the server");
    expect(errorText(400, "Wrong confirmation version")).toBe("Wrong confirmation version");
    expect(errorText(422, [{ loc: ["body", "effective_from"], msg: "Field required" }])).toBe("Bad request: effective_from Field required");
    expect(errorText(500, "boom")).toBe("Server error (500): boom");
    expect(errorText(503, "Starting jobs is unavailable")).toBe("Starting jobs is unavailable");
    expect(errorText(404, null)).toBe("Not found");
  });

  it("sends Authorization when a token is stored; 503 is marked unavailable", async () => {
    const store: Record<string, string> = {};
    vi.stubGlobal("localStorage", {
      getItem: (k: string) => store[k] ?? null,
      setItem: (k: string, v: string) => (store[k] = v),
      removeItem: (k: string) => delete store[k],
    });
    setToken("tok-1");
    const calls: [string, RequestInit][] = [];
    vi.stubGlobal("fetch", async (url: string, init: RequestInit) => {
      calls.push([url, init]);
      return new Response(JSON.stringify({ detail: "Data directory unavailable", unavailable: true }), { status: 503 });
    });
    const err = (await post("/data/reviews", { force: true }).catch((e) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.unavailable).toBe(true);
    expect(err.message).toBe("Data directory unavailable");
    const [url, init] = calls[0];
    expect(url).toBe("/api/data/reviews");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer tok-1");
    expect(init.body).toBe('{"force":true}');
    setToken(null);
    expect(getToken()).toBeNull();
  });

  it("no token, no header; a readable message when the server is unreachable", async () => {
    vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
      expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
      throw new TypeError("Failed to fetch");
    });
    const err = (await api("/overview").catch((e) => e)) as ApiError;
    expect(err.status).toBe(0);
    expect(err.message).toContain("Can't reach the server");
  });

  it("query strings drop empty values", () => {
    expect(qs({ a: "x", b: "", c: null, d: undefined, e: 0 })).toBe("?a=x&e=0");
    expect(qs({})).toBe("");
  });
});
