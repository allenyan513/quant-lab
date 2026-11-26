/** 后台的登录（2026-11-25）：和 sweetvaluelab.com 共用 Neon Auth 的账号（谷歌登录）。照 quant-trading/services/web/lib/auth.ts 的做法：
 *
 *  - 登录在浏览器和 Neon 之间完成，会话的 cookie 在 Neon 的域名上；我们的接口从来不碰它，只看 JWT（15 分钟有效）。
 *  - JWT 自己去取：GET <AUTH_URL>/token（带 Neon 的 cookie），回 {"token": "<jwt>"}。不走 SDK 的 getJWTToken：
 *    这个 beta 版里它不存在，调了也不报错，网站踩过（见那个文件的说明）。
 *  - SDK 只用来发起谷歌登录和退出，用到时才加载（不进主包）。
 *  - 后端怎么认这张 JWT、实验室成员和邀请码：quantlab/api/identity.py。
 *
 *  本机的后台（连开发库、不配令牌）后端不校验，这里取不到 JWT 也不影响。
 */

/** Neon Auth 的地址（Neon 项目 quant-trading 的 production 分支）。不是密钥：浏览器本来就要直接访问它。 */
const DEFAULT_AUTH_URL = "https://ep-wandering-water-aqttp7tz.neonauth.c-8.us-east-1.aws.neon.tech/neondb/auth";
export const AUTH_URL: string = (import.meta.env.VITE_NEON_AUTH_URL as string | undefined) || DEFAULT_AUTH_URL;

export type JwtResult = { token: string } | { failure: "unauthenticated" | "unreachable" | "unexpected_shape" };

/** 取到的 JWT 在过期前 60 秒内重复用，不每个请求都去问 Neon。 */
let cached: { token: string; exp: number } | null = null;
/** 刚问过、没有会话：一分钟内不再问（本机的后台、没登录的页面不必每个请求都多一次失败的请求）。 */
let noSessionUntil = 0;

const nowSec = () => Date.now() / 1000;

/** JWT 里的过期时间（秒）。读不出来返回 null。只读不验：验签是后端的事。 */
export function expOf(token: string): number | null {
  const part = token.split(".")[1];
  if (!part) return null;
  try {
    const json = atob(part.replace(/-/g, "+").replace(/_/g, "/").padEnd(Math.ceil(part.length / 4) * 4, "="));
    const exp = (JSON.parse(json) as { exp?: unknown }).exp;
    return typeof exp === "number" ? exp : null;
  } catch {
    return null;
  }
}

/** 谷歌登录完回来，地址栏上带着一次性的 neon_auth_session_verifier。要拿它请求一次 /get-session，Neon 才把会话建起来
 *  （SDK 就是这么做的：adapter-core 的 getSession.onRequest）；直接请求 /token 会是 401。2026-11-25 在 Chrome 里试出来的。 */
export const VERIFIER_PARAM = "neon_auth_session_verifier";

let redeeming: Promise<void> | null = null;

/** 同一时刻只换一次（React 开发模式会把同一步跑两遍；这个参数只能用一次）。 */
function redeemVerifier(fetcher: typeof fetch): Promise<void> {
  redeeming ??= redeemOnce(fetcher).finally(() => (redeeming = null));
  return redeeming;
}

async function redeemOnce(fetcher: typeof fetch): Promise<void> {
  if (typeof location === "undefined") return;
  const url = new URL(location.href);
  const verifier = url.searchParams.get(VERIFIER_PARAM);
  if (!verifier) return;
  const session = new URL(`${AUTH_URL}/get-session`);
  session.searchParams.set(VERIFIER_PARAM, verifier);
  try {
    await fetcher(session.toString(), { credentials: "include" });
  } finally {
    // 一次性的：用过就从地址栏拿掉，免得刷新、复制链接时再带着它
    url.searchParams.delete(VERIFIER_PARAM);
    history.replaceState(history.state, "", url.href);
    noSessionUntil = 0;
  }
}

/** 同一时刻只问 Neon 一次：页面打开时同时发出的十几个接口请求共用这一次（2026-11-26 看到一次打开发了 20 个 /token）。 */
let inflight: Promise<JwtResult> | null = null;

export function getJwt(fetcher: typeof fetch = fetch): Promise<JwtResult> {
  if (cached && cached.exp - 60 > nowSec()) return Promise.resolve({ token: cached.token });
  inflight ??= askNeon(fetcher).finally(() => (inflight = null));
  return inflight;
}

async function askNeon(fetcher: typeof fetch): Promise<JwtResult> {
  try {
    await redeemVerifier(fetcher);
  } catch {
    return { failure: "unreachable" };
  }
  if (Date.now() < noSessionUntil) return { failure: "unauthenticated" };
  let res: Response;
  try {
    res = await fetcher(`${AUTH_URL}/token`, { credentials: "include" });
  } catch {
    return { failure: "unreachable" };
  }
  if (res.status === 401) {
    // 401 是"没有会话"，不是出错
    cached = null;
    noSessionUntil = Date.now() + 60_000;
    return { failure: "unauthenticated" };
  }
  if (!res.ok) return { failure: "unreachable" };
  const body: unknown = await res.json().catch(() => null);
  const token = (body as { token?: unknown } | null)?.token;
  if (typeof token !== "string" || !token) return { failure: "unexpected_shape" };
  cached = { token, exp: expOf(token) ?? nowSec() + 600 };
  return { token };
}

/** 忘掉手上的 JWT（退出、换账号时）。 */
export function forgetJwt(): void {
  cached = null;
  noSessionUntil = 0;
}

export const JWT_FAILURE: Record<Exclude<JwtResult, { token: string }>["failure"], string> = {
  unauthenticated: "Not signed in",
  unreachable: "Can't reach the sign-in service; try again in a moment",
  unexpected_shape: "The sign-in service sent an unexpected reply; this is a problem on our side",
};

interface SocialAuth {
  signIn?: { social?: (a: { provider: string; callbackURL?: string }) => Promise<unknown> };
  signOut?: () => Promise<unknown>;
}

let client: Promise<SocialAuth> | null = null;

/** Neon Auth 的 SDK，用到时才加载。 */
function sdk(): Promise<SocialAuth> {
  client ??= Promise.all([import("@neondatabase/neon-js/auth"), import("@neondatabase/neon-js/auth/react/adapters")]).then(
    ([{ createAuthClient }, { BetterAuthReactAdapter }]) =>
      createAuthClient(AUTH_URL, { adapter: BetterAuthReactAdapter() }) as unknown as SocialAuth,
  );
  return client;
}

/** Better Auth 出错时不抛，而是回 {data, error}：两种失败都要看。返回一句错误，没出错返回 null。 */
async function attempt(run: () => Promise<unknown>): Promise<string | null> {
  try {
    const res = (await run()) as { error?: { message?: unknown } | null } | null;
    const err = res && typeof res === "object" ? res.error : null;
    if (!err) return null;
    return typeof err === "object" && typeof err.message === "string" ? err.message : "Sign-in failed";
  } catch (e) {
    return e instanceof Error ? e.message : String(e);
  }
}

/** 用谷歌登录：页面会跳到谷歌，登录完回到 callbackURL。 */
export async function signInWithGoogle(callbackURL: string): Promise<string | null> {
  const fn = (await sdk()).signIn?.social;
  if (!fn) return "Google sign-in is not available in this build";
  return attempt(() => fn({ provider: "google", callbackURL }));
}

/** 退出 Neon 的会话。sweetvaluelab.com 那边也会跟着退出（同一个账号、同一个会话）。 */
export async function signOutNeon(): Promise<string | null> {
  forgetJwt();
  const fn = (await sdk()).signOut;
  return fn ? attempt(() => fn()) : null;
}
