/** Thin wrapper around fetch: adds credentials (Authorization: Bearer), redirects to the sign-in page on 401, turns errors into readable messages.
 * Credentials: use the master token if the browser has one (emergency, machines); otherwise the Neon Auth JWT (lib/auth.ts, QuantLab's own accounts). */
import { DASHBOARD, getJwt } from "../lib/auth";

export class ApiError extends Error {
  status: number;
  /** 503: a module this feature depends on is not there yet (the provider's explanation is in message). */
  unavailable: boolean;
  constructor(status: number, message: string, unavailable = false) {
    super(message);
    this.status = status;
    this.unavailable = unavailable;
  }
}

/** A failed request -> one sentence. detail is the explanation from the backend (FastAPI detail: a string, or a list of validation errors). */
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

/** The sign-in page of the public site (web/src/site/). */
export const LOGIN = "/login";

/** The master token (QUANTLAB_API_TOKEN) is stored in this browser, enter it once: for Allen's emergencies only, normally sign in with an account. A local server does no check, so no need to enter it. */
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
    /* the browser will not let us store it: it has to be entered again on every open */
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
    // only the dashboard sends a signed-out person to sign in; the public site's pages ask "who am I" and expect a 401
    if (res.status === 401 && typeof window !== "undefined" && location.pathname.startsWith(DASHBOARD)) {
      location.assign(`${LOGIN}?next=${encodeURIComponent(location.pathname + location.search)}`);
    }
    throw new ApiError(res.status, errorText(res.status, detail), res.status === 503);
  }
  return data as T;
}

export const get = <T>(path: string) => api<T>(path);
export const post = <T>(path: string, body: unknown = {}) => api<T>(path, { method: "POST", body });
export const patch = <T>(path: string, body: unknown = {}) => api<T>(path, { method: "PATCH", body });

/** Build the query string: empty values are left out. */
export function qs(params: Record<string, string | number | boolean | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== "") q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** Fetch plain text only (strategy files). */
export async function getText(path: string): Promise<string> {
  const res = await fetch(`/api${path}`, { headers: await authHeaders() });
  const text = await res.text();
  if (!res.ok) {
    let detail: unknown = text;
    try {
      detail = JSON.parse(text).detail;
    } catch {
      /* not JSON */
    }
    throw new ApiError(res.status, errorText(res.status, detail), res.status === 503);
  }
  return text;
}
