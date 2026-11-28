/** The sign-in pages of the public site (2026-11-28: quant-lab's own accounts in its own Neon Auth; lib/auth.ts):
 *
 *   /login             Google, or email and password. Already signed in: straight on to ?next (a /dashboard path)
 *   /signup            Google, or name + email + password; then the 6-digit code from the email (Neon Auth sends it; valid 15 minutes)
 *   /forgot-password   email -> a reset link (valid 1 hour), sent by Neon Auth
 *   /reset-password    ?token=... from that link -> a new password
 *
 * Who may enter is decided by the backend (/api/lab/me, quantlab/api/identity.py): any account with a verified email; disabled accounts stay out.
 * The master token (QCLAB_API_TOKEN) entry is tucked under the sign-in form, for Allen's emergencies only. */
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { get, getToken, setToken } from "../api/client";
import type { LabMe } from "../api/types";
import { Button, fieldStyle } from "../components/console";
import { Field } from "../design/tool-ui";
import { Panel, PanelFoot, PanelHead, Pill } from "../design/ui";
import {
  getJwt,
  JWT_FAILURE,
  MIN_PASSWORD,
  requestPasswordReset,
  resendVerification,
  resetPassword,
  safeNext,
  signInWithEmail,
  signInWithGoogle,
  signOutNeon,
  signUpWithEmail,
  verifyEmailCode,
} from "../lib/auth";
import { SitePage } from "./chrome";

function AuthPage({ children }: { children: ReactNode }) {
  return (
    <SitePage footer={false}>
      <div className="st-auth">
        <div className="cx-stack">{children}</div>
      </div>
    </SitePage>
  );
}

function ErrorLine({ text }: { text: string }) {
  return (
    <div className="cx-inline">
      <Pill tone="down">Failed</Pill>
      <span className="c-down">{text}</span>
    </div>
  );
}

function Note({ text }: { text: string }) {
  return (
    <div className="cx-inline">
      <Pill tone="up">Sent</Pill>
      <span>{text}</span>
    </div>
  );
}

function GoogleMark() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden>
      <path fill="var(--text-2)" d="M21.6 12.2c0-.7-.1-1.4-.2-2H12v3.8h5.4a4.6 4.6 0 0 1-2 3v2.5h3.2c1.9-1.7 3-4.3 3-7.3zM12 22c2.7 0 5-.9 6.6-2.4l-3.2-2.5c-.9.6-2 1-3.4 1-2.6 0-4.8-1.8-5.6-4.1H3.1v2.6A10 10 0 0 0 12 22zm-5.6-8a6 6 0 0 1 0-3.9V7.4H3.1a10 10 0 0 0 0 9.2L6.4 14zM12 6c1.5 0 2.8.5 3.8 1.5l2.9-2.9A10 10 0 0 0 3.1 7.4l3.3 2.6C7.2 7.8 9.4 6 12 6z" />
    </svg>
  );
}

/** "Continue with Google": the page leaves for Google and comes back to /login, which goes on to next. */
function GoogleButton({ next, onError }: { next: string; onError: (e: string) => void }) {
  const [busy, setBusy] = useState(false);
  const go = async () => {
    setBusy(true);
    const out = await signInWithGoogle(next);
    if (!out.ok) {
      onError(out.error);
      setBusy(false);
    }
  };
  return (
    <button type="button" className="cx-btn st-google" onClick={() => void go()} disabled={busy}>
      <span className="cx-inline">
        <GoogleMark />
        {busy ? "Redirecting…" : "Continue with Google"}
      </span>
    </button>
  );
}

const input = (props: { value: string; set: (v: string) => void; type?: string; auto?: string; focus?: boolean }) => (
  <input
    type={props.type ?? "text"}
    value={props.value}
    onChange={(e) => props.set(e.target.value)}
    autoComplete={props.auto}
    autoFocus={props.focus}
    required
    style={fieldStyle}
  />
);

type LoginStep = "checking" | "form" | "verify" | "disabled";

export function Login() {
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const [step, setStep] = useState<LoginStep>("checking");
  const [me, setMe] = useState<LabMe>();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  /** Ask the backend who we are: in -> on to next; signed in but not in (unverified, disabled) -> say why; signed out -> the form. */
  const check = async (): Promise<void> => {
    try {
      const m = await get<LabMe>("/lab/me");
      if (m.member) return location.assign(next);
      setMe(m);
      setStep(m.disabled ? "disabled" : "verify");
    } catch {
      if (getToken()) setToken(null); // the stored master token is wrong: forget it
      const jwt = await getJwt();
      if ("failure" in jwt && jwt.failure !== "unauthenticated") setError(JWT_FAILURE[jwt.failure]);
      setStep("form");
    }
  };

  useEffect(() => {
    void check();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [next]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    const out = await signInWithEmail(email, password);
    if (!out.ok) {
      setBusy(false);
      if (out.code === "EMAIL_NOT_VERIFIED") {
        setMe({ kind: "member", member: false, disabled: false, email_verified: false, role: null, permissions: [], managed: true, joined_at: null, user_id: null, email, name: null });
        return setStep("verify");
      }
      return setError(out.error);
    }
    await check();
    setBusy(false);
  };

  const switchAccount = async () => {
    await signOutNeon();
    location.reload();
  };

  if (step === "checking") {
    return (
      <AuthPage>
        <Panel flush>
          <PanelHead title="Signing in" />
          <div className="cx-dialog-body">
            <span className="ui-meta">Checking your session…</span>
          </div>
        </Panel>
      </AuthPage>
    );
  }
  if (step === "verify" && me) return <VerifyEmail email={me.email ?? ""} next={next} onSwitch={() => void switchAccount()} sent={me.user_id === null} />;
  if (step === "disabled" && me) {
    return (
      <AuthPage>
        <Panel flush>
          <PanelHead title="Account disabled" />
          <div className="cx-dialog-body">
            <p className="ui-meta">
              <span className="num">{me.email ?? me.user_id}</span> has been disabled by an admin. Contact the lab if you think this is a mistake.
            </p>
          </div>
          <PanelFoot>
            <span />
            <Button onClick={() => void switchAccount()}>Use another account</Button>
          </PanelFoot>
        </Panel>
      </AuthPage>
    );
  }
  return (
    <AuthPage>
      <form onSubmit={(e) => void submit(e)}>
        <Panel flush>
          <PanelHead title="Sign in to quant-lab" />
          <div className="cx-dialog-body st-form">
            <GoogleButton next={next} onError={setError} />
            <div className="st-or">or with email</div>
            <Field label="Email">{input({ value: email, set: setEmail, type: "email", auto: "email", focus: true })}</Field>
            <Field label="Password">{input({ value: password, set: setPassword, type: "password", auto: "current-password" })}</Field>
            {error && <ErrorLine text={error} />}
          </div>
          <PanelFoot>
            <Link className="st-link ui-meta" to="/forgot-password">
              Forgot password?
            </Link>
            <Button kind="primary" type="submit" disabled={busy || !email.trim() || !password}>
              {busy ? "Signing in…" : "Sign in"}
            </Button>
          </PanelFoot>
        </Panel>
      </form>
      <div className="st-under">
        <span className="ui-meta">
          New here? <Link to={`/signup${next !== "/dashboard" ? `?next=${encodeURIComponent(next)}` : ""}`}>Create an account</Link>
        </span>
      </div>
      <TokenEntry next={next} />
    </AuthPage>
  );
}

/** An email that is not verified yet: enter the 6-digit code Neon Auth sent (on sign-up, and on each sign-in attempt while unverified).
 * A right code signs the person in; then on to next. sent=false (signed in elsewhere, never sent here): the first button sends one. */
function VerifyEmail({ email, next, onSwitch, sent: already = true }: { email: string; next: string; onSwitch?: () => void; sent?: boolean }) {
  const [code, setCode] = useState("");
  const [sent, setSent] = useState<string>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [asked, setAsked] = useState(already);
  const again = async () => {
    setBusy(true);
    setError(undefined);
    const out = await resendVerification(email);
    setBusy(false);
    if (out.ok) {
      setAsked(true);
      setSent(`A new code is on its way to ${email}.`);
    } else setError(out.error);
  };
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    const out = await verifyEmailCode(email, code);
    if (!out.ok) {
      setBusy(false);
      return setError(out.error);
    }
    location.assign(next);
  };
  return (
    <AuthPage>
      <form onSubmit={(e) => void submit(e)}>
        <Panel flush>
          <PanelHead title="Verify your email" note={email || undefined} />
          <div className="cx-dialog-body st-form">
            <p className="ui-meta">
              {asked ? (
                <>
                  We sent a 6-digit code to <span className="num">{email || "your email"}</span>. Enter it here; it expires after 15 minutes. Check the spam
                  folder if it is not in the inbox.
                </>
              ) : (
                <>
                  <span className="num">{email}</span> is not verified yet. Send a code to it, then enter it here.
                </>
              )}
            </p>
            <Field label="Code">
              <input
                value={code}
                onChange={(e) => setCode(e.target.value)}
                inputMode="numeric"
                autoComplete="one-time-code"
                autoFocus
                maxLength={8}
                style={fieldStyle}
              />
            </Field>
            {sent && <Note text={sent} />}
            {error && <ErrorLine text={error} />}
          </div>
          <PanelFoot>
            <Button onClick={() => void again()} disabled={busy || !email}>
              {asked ? "Send a new code" : "Send a code"}
            </Button>
            <Button kind="primary" type="submit" disabled={busy || code.replace(/\s/g, "").length < 6}>
              {busy ? "Checking…" : "Verify"}
            </Button>
          </PanelFoot>
        </Panel>
      </form>
      <div className="st-under">
        {onSwitch ? (
          <button type="button" className="nav-link cx-link ui-meta" onClick={onSwitch}>
            Use another account
          </button>
        ) : (
          <Link className="ui-meta" to="/login">
            Back to sign in
          </Link>
        )}
      </div>
    </AuthPage>
  );
}

export function Signup() {
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const [name, setName] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [verify, setVerify] = useState(false);

  // already signed in and in the lab: there is nothing to sign up for, go on
  useEffect(() => {
    let live = true;
    get<LabMe>("/lab/me")
      .then((m) => live && m.member && location.assign(next))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [next]);

  const short = password.length > 0 && password.length < MIN_PASSWORD;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    const out = await signUpWithEmail(name, email, password);
    setBusy(false);
    if (!out.ok) return setError(out.error);
    if (out.verify) return setVerify(true);
    location.assign(next);
  };

  if (verify) return <VerifyEmail email={email.trim()} next={next} />;
  return (
    <AuthPage>
      <form onSubmit={(e) => void submit(e)}>
        <Panel flush>
          <PanelHead title="Create your account" />
          <div className="cx-dialog-body st-form">
            <GoogleButton next={next} onError={setError} />
            <div className="st-or">or with email</div>
            <Field label="Name">{input({ value: name, set: setName, auto: "name", focus: true })}</Field>
            <Field label="Email">{input({ value: email, set: setEmail, type: "email", auto: "email" })}</Field>
            <Field label={`Password (at least ${MIN_PASSWORD} characters)`}>{input({ value: password, set: setPassword, type: "password", auto: "new-password" })}</Field>
            {short && <span className="ui-meta c-warn">At least {MIN_PASSWORD} characters.</span>}
            {error && <ErrorLine text={error} />}
          </div>
          <PanelFoot>
            <span className="ui-meta">We will email you a code to confirm the address.</span>
            <Button kind="primary" type="submit" disabled={busy || !name.trim() || !email.trim() || password.length < MIN_PASSWORD}>
              {busy ? "Creating…" : "Create account"}
            </Button>
          </PanelFoot>
        </Panel>
      </form>
      <div className="st-under">
        <span className="ui-meta">
          Have an account? <Link to="/login">Sign in</Link>
        </span>
      </div>
    </AuthPage>
  );
}

export function ForgotPassword() {
  const [email, setEmail] = useState("");
  const [sent, setSent] = useState<string>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    const out = await requestPasswordReset(email);
    setBusy(false);
    // the same answer whether or not the address has an account: the page must not tell strangers who is signed up
    if (out.ok) setSent(email.trim());
    else setError(out.error);
  };
  return (
    <AuthPage>
      <form onSubmit={(e) => void submit(e)}>
        <Panel flush>
          <PanelHead title="Reset your password" />
          <div className="cx-dialog-body st-form">
            {sent ? (
              <p className="ui-meta">
                If <span className="num">{sent}</span> has an account, a reset link is on its way. It expires after 1 hour. Accounts made with Google have no
                password: use Continue with Google instead.
              </p>
            ) : (
              <>
                <p className="ui-meta">Enter the email you signed up with and we will send you a link to choose a new password.</p>
                <Field label="Email">{input({ value: email, set: setEmail, type: "email", auto: "email", focus: true })}</Field>
              </>
            )}
            {error && <ErrorLine text={error} />}
          </div>
          <PanelFoot>
            <Link className="st-link ui-meta" to="/login">
              Back to sign in
            </Link>
            {!sent && (
              <Button kind="primary" type="submit" disabled={busy || !email.trim()}>
                {busy ? "Sending…" : "Send the link"}
              </Button>
            )}
          </PanelFoot>
        </Panel>
      </form>
    </AuthPage>
  );
}

export function ResetPassword() {
  const [params] = useSearchParams();
  const token = params.get("token") ?? "";
  const expired = params.get("error") !== null || !token;
  const [password, setPassword] = useState("");
  const [again, setAgain] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const mismatch = again.length > 0 && again !== password;
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    const out = await resetPassword(token, password);
    setBusy(false);
    if (out.ok) setDone(true);
    else setError(out.error);
  };
  if (expired) {
    return (
      <AuthPage>
        <Panel flush>
          <PanelHead title="This link no longer works" />
          <div className="cx-dialog-body">
            <p className="ui-meta">Reset links work once and expire after 1 hour. Ask for a new one.</p>
          </div>
          <PanelFoot>
            <span />
            <Link className="st-btn st-btn-primary" to="/forgot-password">
              Send a new link
            </Link>
          </PanelFoot>
        </Panel>
      </AuthPage>
    );
  }
  return (
    <AuthPage>
      <form onSubmit={(e) => void submit(e)}>
        <Panel flush>
          <PanelHead title={done ? "Password changed" : "Choose a new password"} />
          <div className="cx-dialog-body st-form">
            {done ? (
              <p className="ui-meta">Your password is changed. Sign in with it now.</p>
            ) : (
              <>
                <Field label={`New password (at least ${MIN_PASSWORD} characters)`}>{input({ value: password, set: setPassword, type: "password", auto: "new-password", focus: true })}</Field>
                <Field label="The same again">{input({ value: again, set: setAgain, type: "password", auto: "new-password" })}</Field>
                {mismatch && <span className="ui-meta c-warn">The two passwords differ.</span>}
              </>
            )}
            {error && <ErrorLine text={error} />}
          </div>
          <PanelFoot>
            <span />
            {done ? (
              <Link className="st-btn st-btn-primary" to="/login">
                Sign in
              </Link>
            ) : (
              <Button kind="primary" type="submit" disabled={busy || password.length < MIN_PASSWORD || password !== again}>
                {busy ? "Saving…" : "Save the new password"}
              </Button>
            )}
          </PanelFoot>
        </Panel>
      </form>
    </AuthPage>
  );
}

/** Master token entry: it is QCLAB_API_TOKEN (the same one the website and the scheduler use), for Allen's emergencies only. Stored in this browser. */
function TokenEntry({ next }: { next: string }) {
  const [open, setOpen] = useState(false);
  const [token, setValue] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    setToken(token.trim());
    try {
      await get("/runs?limit=1"); // check whether this token is valid
      location.assign(next);
    } catch (err) {
      setToken(null);
      setError((err as Error).message);
      setBusy(false);
    }
  };
  if (!open) {
    return (
      <button type="button" className="nav-link cx-link ui-meta" onClick={() => setOpen(true)}>
        Sign in with the master token (admin emergency)
      </button>
    );
  }
  return (
    <form onSubmit={(e) => void submit(e)}>
      <Panel flush>
        <PanelHead title="Sign in with the master token" note="The token is stored in this browser" />
        <div className="cx-dialog-body">
          <Field label="Token (QCLAB_API_TOKEN)">
            <input type="password" value={token} onChange={(e) => setValue(e.target.value)} autoFocus autoComplete="current-password" style={fieldStyle} />
          </Field>
          {error && <ErrorLine text={error} />}
        </div>
        <PanelFoot>
          <span />
          <Button kind="primary" type="submit" disabled={busy || !token.trim()}>
            {busy ? "Checking…" : "Sign in"}
          </Button>
        </PanelFoot>
      </Panel>
    </form>
  );
}
