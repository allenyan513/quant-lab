/** Account (/dashboard/account): the signed-in person's profile, security and role.
 *
 *   Profile    name (editable: Neon Auth's updateUser; the backend copies it into lab_members on the next request), email, how they sign in, joined
 *   Security   email accounts change their password here (current + new, optionally signing out other devices); Google accounts have none.
 *              "Sign out everywhere" ends every session, this one included
 *   Role       the role and what it allows, in words (quantlab/api/identity.py ROLES)
 *
 * The master token and an open local server have no profile or password: the page says what they are and offers what applies. */
import { useEffect, useState, type FormEvent, type ReactNode } from "react";
import type { LabMe } from "../api/types";
import { Button, fieldStyle, textStyle, useToast } from "../components/console";
import { initials, label } from "../components/me";
import { PageHead, PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Panel, PanelFoot, PanelHead, Pill } from "../design/ui";
import { changePassword, MIN_PASSWORD, signInMethods, signOutEverywhere, updateName } from "../lib/auth";
import { day } from "../lib/format";

/** What each permission means, in the words the page shows (ROLES in identity.py). */
export const CAN: Record<string, string> = {
  read: "See every page of the dashboard",
  write: "Change data: verdicts on suspect values, data issues",
  users: "Manage accounts and roles on the Users page",
};

const METHOD: Record<string, string> = { password: "Email and password", google: "Google" };

function Rows({ rows }: { rows: [string, ReactNode][] }) {
  return (
    <dl className="cx-kv">
      {rows.map(([k, v]) => (
        <div key={k} className="ui-contents">
          <dt>{k}</dt>
          <dd>{v}</dd>
        </div>
      ))}
    </dl>
  );
}

function Failed({ text }: { text: string }) {
  return (
    <div className="cx-inline">
      <Pill tone="down">Failed</Pill>
      <span className="c-down">{text}</span>
    </div>
  );
}

export default function Account({ me, onSignOut }: { me: LabMe; onSignOut?: () => void }) {
  const person = me.kind === "member";
  const [methods, setMethods] = useState<string[]>();
  useEffect(() => {
    if (!person) return;
    void signInMethods().then((r) => setMethods(r.ok ? (r.methods ?? []) : []));
  }, [person]);

  return (
    <>
      <PageHead title="Account" lede="Your profile, password and what your role allows." />
      <PageSection pad="body">
        <div className="cx-stack" style={{ maxWidth: "var(--w-measure)" }}>
          <div className="cx-inline" style={{ gap: 16 }}>
            <span className="cx-avatar cx-avatar-lg" aria-hidden>
              {initials(me)}
            </span>
            <div className="cx-stack" style={{ gap: 4 }}>
              <b style={{ fontSize: "var(--fs-h2)" }}>{label(me)}</b>
              <span className="cx-inline">
                {me.email && <span className="num ui-meta">{me.email}</span>}
                {me.role && <Pill tone={me.permissions.includes("write") ? "accent" : "muted"}>{me.role}</Pill>}
              </span>
            </div>
          </div>

          {person ? <Profile me={me} methods={methods} /> : <NotAPerson me={me} />}
          {person && methods !== undefined && <Security hasPassword={methods.includes("password")} />}
          <Role me={me} />

          {onSignOut && (
            <Panel flush>
              <PanelHead title="Sign out" />
              <PanelFoot>
                <span className="ui-meta">{person ? "Ends the session in this browser." : "Forgets the master token stored in this browser."}</span>
                <Button kind="primary" onClick={onSignOut}>
                  Sign out
                </Button>
              </PanelFoot>
            </Panel>
          )}
        </div>
      </PageSection>
    </>
  );
}

function Profile({ me, methods }: { me: LabMe; methods?: string[] }) {
  const toast = useToast();
  const [name, setName] = useState(me.name ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const changed = name.trim() !== (me.name ?? "") && name.trim().length > 0;
  const save = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    const out = await updateName(name);
    setBusy(false);
    if (!out.ok) return setError(out.error);
    toast("Name saved");
    location.reload(); // the top bar and this page read the new name from the next "who am I"
  };
  return (
    <form onSubmit={(e) => void save(e)}>
      <Panel flush>
        <PanelHead title="Profile" />
        <div className="cx-dialog-body cx-stack">
          <Field label="Name">
            <input value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" style={textStyle} />
          </Field>
          <Rows
            rows={[
              ["Email", <span className="num">{me.email ?? "—"}</span>],
              ["Signs in with", methods === undefined ? "…" : methods.length ? methods.map((m) => METHOD[m] ?? m).join(", ") : "—"],
              ["Joined", <span className="num">{me.joined_at ? day(me.joined_at) : "—"}</span>],
            ]}
          />
          {error && <Failed text={error} />}
        </div>
        <PanelFoot>
          <span className="ui-meta">The email can't be changed here.</span>
          <Button kind="primary" type="submit" disabled={busy || !changed}>
            {busy ? "Saving…" : "Save name"}
          </Button>
        </PanelFoot>
      </Panel>
    </form>
  );
}

function Security({ hasPassword }: { hasPassword: boolean }) {
  const toast = useToast();
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");
  const [again, setAgain] = useState("");
  const [others, setOthers] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  const ready = current.length > 0 && next.length >= MIN_PASSWORD && next === again;
  const change = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    const out = await changePassword(current, next, others);
    setBusy(false);
    if (!out.ok) return setError(out.error);
    setCurrent("");
    setNext("");
    setAgain("");
    toast(others ? "Password changed; other devices are signed out" : "Password changed");
  };
  const everywhere = async () => {
    setBusy(true);
    const out = await signOutEverywhere();
    if (!out.ok) {
      setBusy(false);
      return setError(out.error);
    }
    location.assign("/");
  };
  return (
    <Panel flush>
      <PanelHead title="Security" />
      {hasPassword ? (
        <form onSubmit={(e) => void change(e)}>
          <div className="cx-dialog-body cx-stack">
            <Field label="Current password">
              <input type="password" value={current} onChange={(e) => setCurrent(e.target.value)} autoComplete="current-password" style={fieldStyle} />
            </Field>
            <Field label={`New password (at least ${MIN_PASSWORD} characters)`}>
              <input type="password" value={next} onChange={(e) => setNext(e.target.value)} autoComplete="new-password" style={fieldStyle} />
            </Field>
            <Field label="The new password again">
              <input type="password" value={again} onChange={(e) => setAgain(e.target.value)} autoComplete="new-password" style={fieldStyle} />
            </Field>
            {again.length > 0 && again !== next && <span className="ui-meta c-warn">The two new passwords differ.</span>}
            <label className="cx-inline ui-meta">
              <input type="checkbox" checked={others} onChange={(e) => setOthers(e.target.checked)} /> Sign out my other devices
            </label>
            {error && <Failed text={error} />}
          </div>
          <PanelFoot>
            <Button onClick={() => void everywhere()} disabled={busy}>
              Sign out everywhere
            </Button>
            <Button kind="primary" type="submit" disabled={busy || !ready}>
              {busy ? "Saving…" : "Change password"}
            </Button>
          </PanelFoot>
        </form>
      ) : (
        <>
          <div className="cx-dialog-body">
            <p className="ui-meta">You sign in with Google, so there is no password to change here. Manage it in your Google account.</p>
            {error && <Failed text={error} />}
          </div>
          <PanelFoot>
            <span className="ui-meta">Ends every session, this browser included.</span>
            <Button onClick={() => void everywhere()} disabled={busy}>
              Sign out everywhere
            </Button>
          </PanelFoot>
        </>
      )}
    </Panel>
  );
}

function Role({ me }: { me: LabMe }) {
  return (
    <Panel flush>
      <PanelHead title="Role" note={me.role ?? undefined} />
      <div className="cx-dialog-body cx-stack">
        <ul className="cx-stack" style={{ margin: 0, paddingLeft: 18 }}>
          {me.permissions.map((p) => (
            <li key={p}>{CAN[p] ?? p}</li>
          ))}
        </ul>
        {!me.managed && (
          <p className="ui-meta">
            This server's database account can't read the member list (local development), so everyone here is a member. Your real role is on
            lab.sweetvaluelab.com.
          </p>
        )}
        {me.kind === "member" && me.managed && !me.permissions.includes("users") && <p className="ui-meta">Roles are given by an admin.</p>}
      </div>
    </Panel>
  );
}

function NotAPerson({ me }: { me: LabMe }) {
  return (
    <Panel flush>
      <PanelHead title={me.kind === "machine" ? "Master token" : "Open local server"} />
      <div className="cx-dialog-body">
        <p className="ui-meta">
          {me.kind === "machine"
            ? "This browser uses the master token (QUANTLAB_API_TOKEN): admin rights, no profile or password. Sign out to forget it."
            : "This server checks no sign-in (a local server started without the sign-in address): everyone is admin. There is no account to show."}
        </p>
      </div>
    </Panel>
  );
}
