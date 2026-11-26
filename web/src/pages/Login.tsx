import { useEffect, useState, type FormEvent } from "react";
import { useSearchParams } from "react-router-dom";
import { get, post, setToken, getToken } from "../api/client";
import type { LabMe } from "../api/types";
import { Button, fieldStyle } from "../components/console";
import { Field } from "../design/tool-ui";
import { Panel, PanelFoot, PanelHead, Pill } from "../design/ui";
import { getJwt, JWT_FAILURE, signInWithGoogle, signOutNeon } from "../lib/auth";

/** 只跳站内的 /console 地址：next 来自地址栏，照着绝对地址跳就成了开放跳转。 */
export function safeNext(next: string | null): string {
  return next && next.startsWith("/console") && !next.startsWith("//") ? next : "/console";
}

type Step = "checking" | "signin" | "join" | "disabled";

/** 登录（2026-11-25）：用 sweetvaluelab 的账号（谷歌）登录；第一次进实验室填邀请码。
 *  先问一次"我是谁"（/api/lab/me：浏览器里有主令牌就带主令牌，否则带 Neon 的 JWT）：
 *    是成员 → 回到要去的页面；登录了但还不是成员 → 填邀请码；停用了 → 说清楚；没登录 → 谷歌登录。
 *  主令牌（QCLAB_API_TOKEN）的入口收在下面，只给 Allen 应急用。 */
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
        if (getToken()) setToken(null); // 存着的主令牌不对：忘掉它，走谷歌登录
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
    // 谷歌登录完回到这一页，再问一次"我是谁"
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

/** 登录了、还不是实验室成员：填邀请码。 */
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

/** 主令牌的入口：就是 QCLAB_API_TOKEN（和网站、GitHub 用的同一把），只给 Allen 应急。存在这个浏览器里。 */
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
      await get("/products"); // 试一下这把令牌对不对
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
