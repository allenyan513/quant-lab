/** fetch 的薄封装：带上凭证（Authorization: Bearer）、401 跳到登录页、错误变成中文提示。
 *  凭证：浏览器里存着主令牌就用它（应急、机器）；否则用 Neon Auth 的 JWT（lib/auth.ts，和 sweetvaluelab 共用的账号）。 */
import { getJwt } from "../lib/auth";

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
  if (status === 0) return "Can't reach the server: check that the backend is running";
  if (status === 401) return "Not signed in, or the session expired";
  if (status === 403) return said || "Not allowed";
  if (status === 404) return said || "Not found";
  if (status === 422) return said ? `Bad request: ${said}` : "Bad request";
  if (status === 503) return said || "This feature is unavailable right now";
  if (status >= 500) return `Server error (${status})${said ? ": " + said : ""}`;
  return said || `Request failed (${status})`;
}

function describe(detail: unknown): string {
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((d) => (d && typeof d === "object" && "msg" in d ? `${(d.loc ?? []).slice(1).join(".")} ${d.msg}` : String(d)))
      .join("; ");
  }
  return "";
}

export const LOGIN = "/console/login";

/** 主令牌（QCLAB_API_TOKEN）存在这个浏览器里，填一次就行：只给 Allen 应急用，平时用谷歌登录。本机的服务不校验，不用填。 */
const TOKEN_KEY = "quantlab_token";

export function getToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setToken(token: string | null): void {
  try {
    if (token) localStorage.setItem(TOKEN_KEY, token);
    else localStorage.removeItem(TOKEN_KEY);
  } catch {
    /* 浏览器不让存：每次打开都要重新填 */
  }
}

async function authHeaders(): Promise<Record<string, string>> {
  const token = getToken();
  if (token) return { Authorization: `Bearer ${token}` };
  const jwt = await getJwt();
  return "token" in jwt ? { Authorization: `Bearer ${jwt.token}` } : {};
}

export async function api<T>(path: string, init: { method?: string; body?: unknown } = {}): Promise<T> {
  const method = init.method ?? "GET";
  const headers = await authHeaders();
  if (init.body !== undefined) headers["Content-Type"] = "application/json";
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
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
    if (res.status === 401 && typeof window !== "undefined" && !location.pathname.startsWith(LOGIN)) {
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
  const res = await fetch(`/api${path}`, { headers: await authHeaders() });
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
