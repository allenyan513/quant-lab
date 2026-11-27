/** Console sign-in (2026-11-25): shares the Neon Auth accounts (Google sign-in) with sweetvaluelab.com. Follows quant-trading/services/web/lib/auth.ts:
 *
 * - Sign-in happens between the browser and Neon; the session cookie lives on Neon's domain. Our API never touches it, it only sees the JWT (valid 15 minutes).
 * - We fetch the JWT ourselves: GET <AUTH_URL>/token (with the Neon cookie) returns {"token": "<jwt>"}. We do not use the SDK's getJWTToken:
 *   it does not exist in this beta and calling it raises no error; the website hit this (see the note in that file).
 * - The SDK is only used to start Google sign-in and to sign out, loaded on demand (not in the main bundle).
 * - How the backend validates this JWT, lab members and invite codes: quantlab/api/identity.py.
 *
 * On a local console (dev database, no token configured) the backend does no check, so failing to get a JWT here does not matter.
 */

/** Neon Auth URL (production branch of the Neon project quant-trading). Not a secret: the browser has to reach it directly. */
const DEFAULT_AUTH_URL = "https://ep-wandering-water-aqttp7tz.neonauth.c-8.us-east-1.aws.neon.tech/neondb/auth";
export const AUTH_URL: string = (import.meta.env.VITE_NEON_AUTH_URL as string | undefined) || DEFAULT_AUTH_URL;

export type JwtResult = { token: string } | { failure: "unauthenticated" | "unreachable" | "unexpected_shape" };

/** A fetched JWT is reused until 60 seconds before it expires, instead of asking Neon on every request. */
let cached: { token: string; exp: number } | null = null;
/** Just asked and there was no session: do not ask again for a minute (a local console or a signed-out page should not add a failing request to every call). */
let noSessionUntil = 0;

const nowSec = () => Date.now() / 1000;

/** Expiry time (seconds) inside the JWT. Returns null if it cannot be read. Read only, not verified: verifying the signature is the backend's job. */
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

/** After Google sign-in the address bar carries a one-time neon_auth_session_verifier. We must send one /get-session request with it before Neon creates the session
 * (this is what the SDK does: getSession.onRequest in adapter-core); requesting /token directly gives 401. Found by trying in Chrome on 2026-11-25. */
export const VERIFIER_PARAM = "neon_auth_session_verifier";

let redeeming: Promise<void> | null = null;

/** Exchange only once at a time (React dev mode runs the same step twice; this parameter can be used only once). */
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
    // one-time: remove it from the address bar once used, so a refresh or a copied link does not carry it again
    url.searchParams.delete(VERIFIER_PARAM);
    history.replaceState(history.state, "", url.href);
    noSessionUntil = 0;
  }
}

/** Ask Neon only once at a time: the dozen-plus API requests fired when a page opens share this one (2026-11-26: saw 20 /token calls on a single page open). */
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
    // 401 means "no session", not an error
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

/** Forget the JWT we hold (on sign-out or account switch). */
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

/** The Neon Auth SDK, loaded on demand. */
function sdk(): Promise<SocialAuth> {
  client ??= Promise.all([import("@neondatabase/neon-js/auth"), import("@neondatabase/neon-js/auth/react/adapters")]).then(
    ([{ createAuthClient }, { BetterAuthReactAdapter }]) =>
      createAuthClient(AUTH_URL, { adapter: BetterAuthReactAdapter() }) as unknown as SocialAuth,
  );
  return client;
}

/** Better Auth does not throw on errors but returns {data, error}: check both kinds of failure. Returns an error message, or null if there was no error. */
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

/** Sign in with Google: the page goes to Google and comes back to callbackURL when done. */
export async function signInWithGoogle(callbackURL: string): Promise<string | null> {
  const fn = (await sdk()).signIn?.social;
  if (!fn) return "Google sign-in is not available in this build";
  return attempt(() => fn({ provider: "google", callbackURL }));
}

/** Sign out of the Neon session. sweetvaluelab.com is signed out too (same account, same session). */
export async function signOutNeon(): Promise<string | null> {
  forgetJwt();
  const fn = (await sdk()).signOut;
  return fn ? attempt(() => fn()) : null;
}
