/** Account (/dashboard/account): who is signed in, what their role lets them do, and sign out.
 * Three kinds of caller (quantlab/api/identity.py): a signed-in person (member), the master token (machine), or a local server with no sign-in (local). */
import type { LabMe } from "../api/types";
import { Button } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Facts, Loading, Panel, PanelFoot, PanelHead, Pill } from "../design/ui";

/** What each permission means, in the words the page shows (ROLES in identity.py). */
const CAN: Record<string, string> = {
  read: "See every dashboard page",
  write: "Change data: verdicts on suspect values, data issues",
  users: "Manage accounts and roles (Users page)",
};

const KIND: Record<string, string> = {
  member: "Your account",
  machine: "The master token (QCLAB_API_TOKEN), stored in this browser",
  local: "A local server with no sign-in configured: everything is allowed on this machine",
};

export default function Account({ me, onSignOut }: { me?: LabMe; onSignOut?: () => void }) {
  if (!me) return <Loading what="your account" />;
  const local = me.kind === "local";
  return (
    <>
      <PageHead title="Account" lede="Who is signed in to the dashboard and what the role allows." />
      <PageSection pad="body">
        <div style={{ maxWidth: "var(--w-measure)" }}>
        <Panel flush>
          <PanelHead title={me.name ?? me.email ?? (me.kind === "machine" ? "Master token" : "Local")} note={KIND[me.kind] ?? me.kind} />
          <div className="cx-dialog-body">
            <Facts
              rows={[
                { label: "Email", value: me.email ?? "—" },
                { label: "Name", value: me.name ?? "—", num: false },
                {
                  label: "Role",
                  value: me.role ? <Pill tone={me.permissions.includes("write") ? "accent" : "muted"}>{me.role}</Pill> : "—",
                  num: false,
                },
                {
                  label: "Can",
                  value: me.permissions.length ? (
                    <span className="cx-stack">
                      {me.permissions.map((p) => (
                        <span key={p}>{CAN[p] ?? p}</span>
                      ))}
                    </span>
                  ) : (
                    "—"
                  ),
                  num: false,
                },
                { label: "Account id", value: me.user_id ?? "—" },
              ]}
            />
          </div>
          <PanelFoot>
            {me.kind === "member" ? (
              <a className="nav-link cx-link ui-meta" href="/forgot-password">
                Change password
              </a>
            ) : (
              <span className="ui-meta">{local ? "Nothing to sign out of on a local server." : ""}</span>
            )}
            {onSignOut && (
              <Button kind="primary" onClick={onSignOut}>
                Sign out
              </Button>
            )}
          </PanelFoot>
        </Panel>
        </div>
      </PageSection>
    </>
  );
}
