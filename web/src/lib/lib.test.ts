import { afterEach, describe, expect, it, vi } from "vitest";
import { api, ApiError, errorText, getToken, post, qs, setToken } from "../api/client";
import { toCsv } from "./csv";
import { day, duration, int, money, num, pct, signed, time } from "./format";
import { GRADE_LINE, productState, runState } from "./grades";

describe("格式化", () => {
  it("日期和时刻", () => {
    expect(day("2025-01-02T12:00:00-05:00")).toBe("2025-01-02");
    expect(day(null)).toBe("—");
    expect(time("2025-01-02T04:40:40Z")).toBe("2025-01-01 23:40");          // 美东
    expect(time("2025-07-02T04:40:40Z")).toBe("2025-07-02 00:40");          // 夏令时
    expect(time(null)).toBe("—");
  });
  it("数字", () => {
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
  it("用时", () => {
    expect(duration("2025-01-01T12:00:00Z", "2025-01-01T12:03:20Z")).toBe("3 分 20 秒");
    expect(duration("2025-01-01T12:00:00Z", "2025-01-01T12:00:40Z")).toBe("40 秒");
    expect(duration("2025-01-01T12:00:00Z", null)).toBe("—");
  });
  it("CSV", () => {
    expect(toCsv([{ a: "x,y", b: null, c: 'say "hi"' }], ["a", "b", "c"])).toBe('a,b,c\n"x,y",,"say ""hi"""');
  });
});

describe("档位和状态", () => {
  it("档位的线用 Terminal 的 token：两头实，浅的两档虚线", () => {
    expect(GRADE_LINE.S).toEqual({ token: "--up" });
    expect(GRADE_LINE.A).toEqual({ token: "--up", dashed: true });
    expect(GRADE_LINE.D).toEqual({ token: "--down" });
  });
  it("状态的中文", () => {
    expect(runState("succeeded", null, true)).toEqual({ text: "已发布", tone: "up" });
    expect(runState("running").tone).toBe("accent");
    expect(productState("not_started").tone).toBe("warn");
    expect(runState("failed", "data_not_ready").text).toBe("失败：数据还没到");
    expect(runState("failed", "something_new").text).toBe("失败：something_new");
    expect(productState("failed:timeout").text).toBe("失败：超时");
    expect(productState("no_primary").text).toBe("没有当前版本");
  });
});

describe("client", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("错误变成中文", () => {
    expect(errorText(0, null)).toContain("连不上服务");
    expect(errorText(400, "确认的版本号不对")).toBe("确认的版本号不对");
    expect(errorText(422, [{ loc: ["body", "effective_from"], msg: "Field required" }])).toBe("参数不对：effective_from Field required");
    expect(errorText(500, "boom")).toBe("服务出错了（500）：boom");
    expect(errorText(503, "启动任务暂不可用")).toBe("启动任务暂不可用");
    expect(errorText(404, null)).toBe("没有找到");
  });

  it("存了令牌就带 Authorization，503 标成暂不可用", async () => {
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
      return new Response(JSON.stringify({ detail: "数据目录暂不可用", unavailable: true }), { status: 503 });
    });
    const err = (await post("/models/v5/release", { force: true }).catch((e) => e)) as ApiError;
    expect(err).toBeInstanceOf(ApiError);
    expect(err.unavailable).toBe(true);
    expect(err.message).toBe("数据目录暂不可用");
    const [url, init] = calls[0];
    expect(url).toBe("/api/models/v5/release");
    expect((init.headers as Record<string, string>).Authorization).toBe("Bearer tok-1");
    expect(init.body).toBe('{"force":true}');
    setToken(null);
    expect(getToken()).toBeNull();
  });

  it("没存令牌就不带，连不上时给中文", async () => {
    vi.stubGlobal("fetch", async (_url: string, init: RequestInit) => {
      expect((init.headers as Record<string, string>).Authorization).toBeUndefined();
      throw new TypeError("Failed to fetch");
    });
    const err = (await api("/overview").catch((e) => e)) as ApiError;
    expect(err.status).toBe(0);
    expect(err.message).toContain("连不上服务");
  });

  it("查询串去掉空值", () => {
    expect(qs({ a: "x", b: "", c: null, d: undefined, e: 0 })).toBe("?a=x&e=0");
    expect(qs({})).toBe("");
  });
});
