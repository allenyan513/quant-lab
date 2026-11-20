/** fetch 的薄封装：带 cookie、写操作加请求头 X-QuantLab、401 跳登录、错误变成中文提示。 */

export class ApiError extends Error {
  status: number;
  /** 503：这个功能依赖的模块还没有（提供者给的说明在 message 里）。 */
  unavailable: boolean;
  constructor(status: number, message: string, unavailable = false) {
    super(message);
    this.status = status;
    this.unavailable = unavailable;
  }
}

/** 一个失败的请求 → 一句中文。detail 是后端给的说明（FastAPI 的 detail：字符串，或者校验错误的列表）。 */
export function errorText(status: number, detail: unknown): string {
  const said = describe(detail);
  if (status === 0) return "连不上服务：检查后端有没有在跑";
  if (status === 401) return said || "没有登录";
  if (status === 403) return said || "没有权限";
  if (status === 404) return said || "没有找到";
  if (status === 422) return said ? `参数不对：${said}` : "参数不对";
  if (status === 503) return said || "这个功能暂不可用";
  if (status >= 500) return `服务出错了（${status}）${said ? "：" + said : ""}`;
  return said || `请求失败（${status}）`;
}

function describe(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => (d && typeof d === "object" && "msg" in d ? `${(d.loc ?? []).slice(1).join(".")} ${d.msg}` : String(d)))
      .join("；");
  }
  return "";
}

export const LOGIN = "/console/login";

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = init.method ?? "GET";
  const headers: Record<string, string> = {};
  if (method !== "GET") headers["X-QuantLab"] = "1";
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
      credentials: "same-origin",
      body: init.body === undefined ? undefined : JSON.stringify(init.body),
    });
  } catch {
    throw new ApiError(0, errorText(0, null));
  }
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail = data && typeof data === "object" && "detail" in data ? (data as { detail: unknown }).detail : data;
    if (res.status === 401 && !path.startsWith("/login") && typeof window !== "undefined" && !location.pathname.startsWith(LOGIN)) {
      location.assign(`${LOGIN}?next=${encodeURIComponent(location.pathname + location.search)}`);
    }
    throw new ApiError(res.status, errorText(res.status, detail), res.status === 503);
  }
  return data as T;
}

export const get = <T>(path: string) => api<T>(path);
export const post = <T>(path: string, body: unknown = {}) => api<T>(path, { method: "POST", body });

/** 拼查询串：空值不带。 */
export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** 只取纯文本（策略文件）。 */
export async function getText(path: string): Promise<string> {
  const res = await fetch(`/api${path}`, { credentials: "same-origin" });
  const text = await res.text();
  if (!res.ok) {
    let detail: unknown = text;
    try {
      detail = JSON.parse(text).detail;
    } catch {
      /* 不是 JSON */
    }
    throw new ApiError(res.status, errorText(res.status, detail), res.status === 503);
  }
  return text;
}
