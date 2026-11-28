/** Users (/dashboard/users, the users permission): every account in the lab, its role and whether it is disabled (quantlab/api/identity.py).
 * Anyone who signs up with a verified email joins as a member; here an admin promotes, demotes or disables. Your own account can't be changed here,
 * and the last admin can't be removed (the backend answers 409). Every change goes through a confirm dialog and is recorded (who, when).
 * Accounts that never verified their email are not in the lab yet, so not on this page. */
import { useState } from "react";
import { patch } from "../api/client";
import { useApi } from "../api/hooks";
import type { LabMe, LabUser, LabUsers } from "../api/types";
import { Button, ConfirmDialog, DataTable, fieldStyle, Load, Tools, useToast, type Col } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Empty, Pill, Segmented } from "../design/ui";
import { day, time } from "../lib/format";

type Change = { user: LabUser; role?: string; disabled?: boolean };
type Filter = "all" | "active" | "disabled";

const FILTERS: { key: Filter; label: string }[] = [
  { key: "all", label: "All" },
  { key: "active", label: "Active" },
  { key: "disabled", label: "Disabled" },
];

export default function Users({ me }: { me: LabMe }) {
  const allowed = me.permissions.includes("users") && me.managed;
  const q = useApi<LabUsers>(allowed ? "/lab/users" : null);
  const toast = useToast();
  const [change, setChange] = useState<Change>();
  const [filter, setFilter] = useState<Filter>("all");
  const [find, setFind] = useState("");

  if (!allowed) {
    return (
      <PageSection pad="page">
        <Empty>
          {me.managed
            ? "Only admins can manage users."
            : "This server's database account can't read the member list (local development). Manage users on lab.sweetvaluelab.com."}
        </Empty>
      </PageSection>
    );
  }
  const self = (u: LabUser) => me?.user_id != null && u.user_id === me.user_id;

  return (
    <>
      <PageHead title="Users" lede="Everyone who signed up. New accounts join as members once their email is verified; admins can change data and manage this list." />
      <PageSection pad="body">
        <Load q={q} what="accounts">
          {(d) => {
            const needle = find.trim().toLowerCase();
            const rows = d.users.filter(
              (u) =>
                (filter === "all" || (filter === "disabled") === u.disabled) &&
                (!needle || `${u.email ?? ""} ${u.name ?? ""}`.toLowerCase().includes(needle)),
            );
            const admins = d.users.filter((u) => !u.disabled && d.roles.find((r) => r.name === u.role)?.permissions.includes("users")).length;
            const off = d.users.filter((u) => u.disabled).length;
            const roles = d.roles.map((r) => ({ key: r.name, label: r.name }));
            const cols: Col<LabUser>[] = [
              { key: "email", title: "Email", render: (u) => <span className="num">{u.email ?? u.user_id}</span> },
              { key: "name", title: "Name", render: (u) => u.name ?? "—" },
              {
                key: "role",
                title: "Role",
                render: (u) =>
                  self(u) || u.disabled ? (
                    <Pill tone={u.role === "admin" ? "accent" : "muted"}>{u.role}</Pill>
                  ) : (
                    <Segmented options={roles} value={u.role} onChange={(role) => role !== u.role && setChange({ user: u, role })} />
                  ),
              },
              {
                key: "disabled",
                title: "Status",
                render: (u) => (u.disabled ? <Pill tone="down">Disabled</Pill> : <Pill tone="up">Active</Pill>),
              },
              { key: "joined_at", title: "Joined", render: (u) => <span className="num">{day(u.joined_at)}</span> },
              { key: "last_seen_at", title: "Last seen", render: (u) => <span className="num">{u.last_seen_at ? time(u.last_seen_at) : "—"}</span> },
              {
                key: "updated_at",
                title: "Last changed",
                render: (u) =>
                  u.updated_at ? (
                    <span className="ui-meta">
                      <span className="num">{day(u.updated_at)}</span> by {u.updated_by ?? "—"}
                    </span>
                  ) : (
                    "—"
                  ),
              },
              {
                key: "act",
                title: "",
                sort: false,
                render: (u) =>
                  self(u) ? (
                    <span className="ui-meta">You</span>
                  ) : (
                    <Button onClick={() => setChange({ user: u, disabled: !u.disabled })}>
                      {u.disabled ? "Enable" : "Disable"}
                    </Button>
                  ),
              },
            ];
            return (
              <div className="cx-stack">
                <Tools>
                  <Segmented options={FILTERS} value={filter} onChange={setFilter} />
                  <input
                    value={find}
                    onChange={(e) => setFind(e.target.value)}
                    placeholder="Search email or name"
                    aria-label="Search email or name"
                    style={{ ...fieldStyle, width: 240 }}
                  />
                  <span className="ui-meta num">
                    {d.users.length} accounts · {admins} admin{admins === 1 ? "" : "s"} · {off} disabled
                  </span>
                </Tools>
                <span className="ui-meta">
                  Roles: {d.roles.map((r) => `${r.name} (${r.permissions.join(", ")})`).join(" · ")}. Accounts that haven't verified their email yet aren't listed.
                </span>
                <DataTable rows={rows} cols={cols} rowKey={(u) => u.user_id} sort={{ key: "last_seen_at", desc: true }} empty="No accounts here." />
              </div>
            );
          }}
        </Load>
      </PageSection>
      {change && (
        <ConfirmDialog
          title={change.role ? `Make ${change.user.email ?? change.user.user_id} ${change.role}` : `${change.disabled ? "Disable" : "Enable"} ${change.user.email ?? change.user.user_id}`}
          confirm={change.role ? `Make ${change.role}` : change.disabled ? "Disable" : "Enable"}
          danger={change.disabled === true}
          onClose={() => setChange(undefined)}
          onConfirm={async () => {
            await patch(`/lab/users/${encodeURIComponent(change.user.user_id)}`, change.role ? { role: change.role } : { disabled: change.disabled });
            toast("Updated");
            q.reload();
          }}
        >
          <p className="ui-meta">
            {change.role
              ? `Role ${change.user.role} → ${change.role}. It applies on their next request.`
              : change.disabled
                ? "They are signed out of the dashboard on their next request and cannot come back until enabled. Their account and history are kept."
                : "They can use the dashboard again."}
          </p>
        </ConfirmDialog>
      )}
    </>
  );
}
