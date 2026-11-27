import { useEffect, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { get, post, setToken, getToken } from "../api/client";
import type { LabMe } from "../api/types";
import { Button, fieldStyle } from "../components/console";
import { Field } from "../design/tool-ui";
import { Panel, PanelFoot, PanelHead, Pill } from "../design/ui";
import { getJwt, JWT_FAILURE, signInWithGoogle, signOutNeon } from "../lib/auth";

/** Only redirect to in-site /console addresses: next comes from the address bar, and following an absolute address would be an open redirect. */
export function safeNext(next: string | null): string {
  return next && next.startsWith("/console") && !next.startsWith("//") ? next : "/console";
}

type Step = "checking" | "signin" | "join" | "disabled";

/** Sign-in (2026-11-25): sign in with the sweetvaluelab account (Google); on first entry to the lab, enter an invite code.
 * First ask "who am I" once (/api/lab/me: send the master token if the browser has one, otherwise the Neon JWT):
 *   member -> go back to the page we were heading to; signed in but not yet a member -> enter an invite code; disabled -> say so clearly; not signed in -> Google sign-in.
 * The master token (QCLAB_API_TOKEN) entry is tucked at the bottom, for Allen's emergencies only. */
export default function Login() {
  const [params] = useSearchParams();
  const next = safeNext(params.get("next"));
  const [step, setStep] = useState<Step>("checking");
  const [me, setMe] = useState<LabMe>();
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let live = true;
    void (async () => {
      try {
        const m = await get<LabMe>("/lab/me");
        if (!live) return;
        if (m.member) return location.assign(next);
        setMe(m);
        setStep(m.disabled ? "disabled" : "join");
      } catch {
        if (!live) return;
        if (getToken()) setToken(null); // the stored master token is wrong: forget it, use Google sign-in
        const jwt = await getJwt();
        if (live && "failure" in jwt && jwt.failure !== "unauthenticated") setError(JWT_FAILURE[jwt.failure]);
        if (live) setStep("signin");
      }
    })();
    return () => {
      live = false;
    };
  }, [next]);

  const google = async () => {
    setBusy(true);
    setError(undefined);
    // after Google sign-in we come back to this page; ask "who am I" again
    const err = await signInWithGoogle(`${location.origin}/console/login?next=${encodeURIComponent(next)}`);
    if (err) {
      setError(err);
      setBusy(false);
    }
  };

  const switchAccount = async () => {
    setBusy(true);
    await signOutNeon();
    location.reload();
  };

  return (
    <div className="cx-login">
      <div className="cx-stack">
        {step === "checking" && (
          <Panel flush>
            <PanelHead title="Opening the console" />
            <div className="cx-dialog-body">
              <span className="ui-meta">Checking sign-in…</span>
            </div>
          </Panel>
        )}
        {step === "signin" && (
          <Panel flush>
            <PanelHead title="Sign in to quant-lab" note="Same account as sweetvaluelab.com" />
            <div className="cx-dialog-body">
              <p className="ui-meta">Sign in with your Google account. The first time, you will need an invite code.</p>
              {error && <ErrorLine text={error} />}
            </div>
            <PanelFoot>
              <span />
              <Button kind="primary" onClick={() => void google()} disabled={busy}>
                {busy ? "Redirecting…" : "Sign in with Google"}
              </Button>
            </PanelFoot>
          </Panel>
        )}
        {step === "join" && me && <Join me={me} next={next} onSwitch={() => void switchAccount()} busy={busy} />}
        {step === "disabled" && me && (
          <Panel flush>
            <PanelHead title="Account disabled" />
            <div className="cx-dialog-body">
              <p className="ui-meta">
                <span className="num">{me.email ?? me.user_id}</span> has been disabled in the lab. Contact Allen if you have questions.
              </p>
            </div>
            <PanelFoot>
              <span />
              <Button onClick={() => void switchAccount()} disabled={busy}>
                Use another account
              </Button>
            </PanelFoot>
          </Panel>
        )}
        {step !== "checking" && <TokenEntry next={next} />}
      </div>
    </div>
  );
}

/** Signed in but not yet a lab member: enter an invite code. */
function Join({ me, next, onSwitch, busy }: { me: LabMe; next: string; onSwitch: () => void; busy: boolean }) {
  const [code, setCode] = useState("");
  const [error, setError] = useState<string>();
  const [sending, setSending] = useState(false);
  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setSending(true);
    setError(undefined);
    try {
      await post("/lab/join", { invite_code: code });
      location.assign(next);
    } catch (err) {
      setError((err as Error).message);
      setSending(false);
    }
  };
  return (
    <form onSubmit={(e) => void submit(e)}>
      <Panel flush>
        <PanelHead title="Join the lab" note={me.email ?? undefined} />
        <div className="cx-dialog-body">
          <p className="ui-meta">First time here: enter the invite code Allen gave you.</p>
          <Field label="Invite code">
            <input value={code} onChange={(e) => setCode(e.target.value)} autoFocus autoComplete="off" style={fieldStyle} />
          </Field>
          {error && <ErrorLine text={error} />}
        </div>
        <PanelFoot>
          <Button onClick={onSwitch} disabled={busy || sending}>
            Use another account
          </Button>
          <Button kind="primary" type="submit" disabled={sending || !code.trim()}>
            {sending ? "Checking…" : "Join"}
          </Button>
        </PanelFoot>
      </Panel>
    </form>
  );
}

/** Master token entry: it is QCLAB_API_TOKEN (the same one the website and GitHub use), for Allen's emergencies only. Stored in this browser. */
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

function ErrorLine({ text }: { text: string }) {
  return (
    <div className="cx-inline">
      <Pill tone="down">Failed</Pill>
      <span className="c-down">{text}</span>
    </div>
  );
}
