/** Dashboard sign-in (2026-11-28: quant-lab's own accounts, separate from sweetvaluelab.com). Neon Auth (managed Better Auth) on the
 * Neon project that holds the qclab database: Google sign-in, or email and password with a 6-digit verification code and a password reset link.
 * Its emails are sent by Neon Auth itself (its shared sender for now; a custom SMTP such as Resend can replace it in the Neon console with no code change,
 * since codes work with both; see .claude/rules/deploy.md "Accounts").
 *
 * - Sign-in happens between the browser and Neon; the session cookie lives on Neon's domain. Our API never touches it, it only sees the JWT (valid 15 minutes).
 * - We fetch the JWT ourselves: GET <AUTH_URL>/token (with the Neon cookie) returns {"token": "<jwt>"}. We do not use the SDK's getJWTToken:
 *   it does not exist in this beta and calling it raises no error; the website hit this (see the note in that file).
 * - The SDK is only used for the sign-in, sign-up, reset and sign-out calls, loaded on demand (not in the main bundle).
 * - How the backend validates this JWT, roles and the users admin: quantlab/api/identity.py.
 *
 * On a local console (dev database, no token configured) the backend does no check, so failing to get a JWT here does not matter.
 */

/** quant-lab's Neon Auth URL (Neon project qclab, branch main, database qclab; turned on 2026-11-28). Not a secret: the browser has to reach it directly.
 * VITE_NEON_AUTH_URL (web/.env.production) can point a build elsewhere; the default is the same address. */
const DEFAULT_AUTH_URL = "https://ep-winter-waterfall-b7mk4e0o.neonauth.c-13.us-east-1.aws.neon.tech/qclab/auth";
export const AUTH_URL: string = (import.meta.env.VITE_NEON_AUTH_URL as string | undefined) || DEFAULT_AUTH_URL;

/** Where to go after signing in: only paths on this site under /dashboard. next comes from the address bar, and following an absolute address would be an open redirect. */
export const DASHBOARD = "/dashboard";
export function safeNext(next: string | null): string {
  return next && (next === DASHBOARD || next.startsWith(`${DASHBOARD}/`) || next.startsWith(`${DASHBOARD}?`)) && !next.startsWith("//") ? next : DASHBOARD;
}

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

type Result = Promise<unknown>;
interface AuthClient {
  signIn?: {
    social?: (a: { provider: string; callbackURL?: string }) => Result;
    email?: (a: { email: string; password: string; callbackURL?: string }) => Result;
  };
  signUp?: { email?: (a: { email: string; password: string; name: string; callbackURL?: string }) => Result };
  requestPasswordReset?: (a: { email: string; redirectTo: string }) => Result;
  resetPassword?: (a: { newPassword: string; token: string }) => Result;
  updateUser?: (a: { name: string }) => Result;
  listAccounts?: () => Result;
  changePassword?: (a: { currentPassword: string; newPassword: string; revokeOtherSessions?: boolean }) => Result;
  revokeSessions?: () => Result;
  emailOtp?: {
    sendVerificationOtp?: (a: { email: string; type: "email-verification" }) => Result;
    verifyEmail?: (a: { email: string; otp: string }) => Result;
  };
  signOut?: () => Result;
}

let client: Promise<AuthClient> | null = null;

/** The Neon Auth SDK, loaded on demand. */
function sdk(): Promise<AuthClient> {
  client ??= Promise.all([import("@neondatabase/neon-js/auth"), import("@neondatabase/neon-js/auth/react/adapters")]).then(
    ([{ createAuthClient }, { BetterAuthReactAdapter }]) =>
      createAuthClient(AUTH_URL, { adapter: BetterAuthReactAdapter() }) as unknown as AuthClient,
  );
  return client;
}

/** What a call to Better Auth gave back: it does not throw on errors but returns {data, error}. */
export type Outcome = { ok: true; data: unknown } | { ok: false; error: string; code?: string };

/** Better Auth does not throw on errors but returns {data, error}: check both kinds of failure. */
export async function attempt(run: () => Result): Promise<Outcome> {
  try {
    const res = (await run()) as { data?: unknown; error?: { message?: unknown; code?: unknown } | null } | null;
    const err = res && typeof res === "object" ? res.error : null;
    if (!err) return { ok: true, data: res && typeof res === "object" ? res.data : null };
    const message = typeof err === "object" && typeof err.message === "string" ? err.message : "Sign-in failed";
    const code = typeof err === "object" && typeof err.code === "string" ? err.code : undefined;
    return { ok: false, error: message, code };
  } catch (e) {
    return { ok: false, error: e instanceof Error ? e.message : String(e) };
  }
}

const missing = (what: string): Outcome => ({ ok: false, error: `${what} is not available in this build` });

/** The address the browser lands on after leaving for Neon (Google, a verification link): back to this site. */
const here = (path: string) => `${location.origin}${path}`;

/** Sign in with Google: the page goes to Google and comes back to the login page (which then goes on to next). */
export async function signInWithGoogle(next: string): Promise<Outcome> {
  const fn = (await sdk()).signIn?.social;
  if (!fn) return missing("Google sign-in");
  return attempt(() => fn({ provider: "google", callbackURL: here(`/login?next=${encodeURIComponent(next)}`) }));
}

export async function signInWithEmail(email: string, password: string): Promise<Outcome> {
  const fn = (await sdk()).signIn?.email;
  if (!fn) return missing("Email sign-in");
  forgetJwt();
  return attempt(() => fn({ email: email.trim(), password }));
}

/** Create an account. Better Auth answers {user: {emailVerified}}: when false, a 6-digit code is on its way (Neon Auth sends it on sign-up)
 * and there is no session until verifyEmailCode. */
export async function signUpWithEmail(name: string, email: string, password: string): Promise<Outcome & { verify?: boolean }> {
  const fn = (await sdk()).signUp?.email;
  if (!fn) return missing("Sign-up");
  forgetJwt();
  const out = await attempt(() => fn({ name: name.trim(), email: email.trim(), password }));
  if (!out.ok) return out;
  const user = (out.data as { user?: { emailVerified?: unknown } } | null)?.user;
  return { ...out, verify: user?.emailVerified === false };
}

/** Check the code from the email. Neon Auth signs the person in when it is right (auto sign-in after verification is on). */
export async function verifyEmailCode(email: string, code: string): Promise<Outcome> {
  const fn = (await sdk()).emailOtp?.verifyEmail;
  if (!fn) return missing("Email verification");
  forgetJwt();
  return attempt(() => fn({ email: email.trim(), otp: code.replace(/\s/g, "") }));
}

/** Send a new code (a code expires after 15 minutes). */
export async function resendVerification(email: string): Promise<Outcome> {
  const fn = (await sdk()).emailOtp?.sendVerificationOtp;
  if (!fn) return missing("Resending the code");
  return attempt(() => fn({ email: email.trim(), type: "email-verification" }));
}

/** Email a reset link. The link goes through Neon and lands on /reset-password?token=... (or ?error=INVALID_TOKEN when it has expired). */
export async function requestPasswordReset(email: string): Promise<Outcome> {
  const fn = (await sdk()).requestPasswordReset;
  if (!fn) return missing("Password reset");
  return attempt(() => fn({ email: email.trim(), redirectTo: here("/reset-password") }));
}

export async function resetPassword(token: string, newPassword: string): Promise<Outcome> {
  const fn = (await sdk()).resetPassword;
  if (!fn) return missing("Password reset");
  return attempt(() => fn({ newPassword, token }));
}

/** Change the name on the account. The next JWT carries it, and the backend copies it into lab_members on that request. */
export async function updateName(name: string): Promise<Outcome> {
  const fn = (await sdk()).updateUser;
  if (!fn) return missing("Changing the name");
  const out = await attempt(() => fn({ name: name.trim() }));
  if (out.ok) forgetJwt(); // the cached JWT still has the old name
  return out;
}

/** How this account signs in: "password" (email and password) and/or "google". Better Auth's accounts: providerId credential / google. */
export async function signInMethods(): Promise<Outcome & { methods?: string[] }> {
  const fn = (await sdk()).listAccounts;
  if (!fn) return missing("Sign-in methods");
  const out = await attempt(() => fn());
  if (!out.ok) return out;
  const rows = Array.isArray(out.data) ? (out.data as { providerId?: unknown; provider?: unknown }[]) : [];
  const methods = rows.map((r) => String(r.providerId ?? r.provider ?? "")).map((p) => (p === "credential" ? "password" : p)).filter(Boolean);
  return { ...out, methods };
}

export async function changePassword(currentPassword: string, newPassword: string, signOutOthers: boolean): Promise<Outcome> {
  const fn = (await sdk()).changePassword;
  if (!fn) return missing("Changing the password");
  return attempt(() => fn({ currentPassword, newPassword, revokeOtherSessions: signOutOthers }));
}

/** Sign out on every device, this one included. */
export async function signOutEverywhere(): Promise<Outcome> {
  const fn = (await sdk()).revokeSessions;
  if (!fn) return missing("Signing out everywhere");
  const out = await attempt(() => fn());
  forgetJwt();
  return out;
}

/** Sign out of the Neon session. */
export async function signOutNeon(): Promise<Outcome> {
  forgetJwt();
  const fn = (await sdk()).signOut;
  return fn ? attempt(() => fn()) : { ok: true, data: null };
}

/** Better Auth's minimum (its default minPasswordLength). The form checks it first so the person is not sent off and back for nothing. */
export const MIN_PASSWORD = 8;
