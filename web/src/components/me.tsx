/** Who is using the dashboard, for every page: App.tsx fetches /api/lab/me once, before anything else is shown, and provides it here.
 * Pages ask for a permission, never a role name (quantlab/api/identity.py ROLES): read, write (change data), users (the Users page). */
import { createContext, useContext } from "react";
import type { LabMe } from "../api/types";
import { Pill } from "../design/ui";

export const MeContext = createContext<LabMe | undefined>(undefined);

export const useMe = () => useContext(MeContext);

export function useCan(permission: string): boolean {
  return useMe()?.permissions.includes(permission) ?? false;
}

/** Shown where a page's write actions would be, for roles without the write permission. */
export function ReadOnlyNote({ what = "change anything here" }: { what?: string }) {
  return (
    <span className="cx-inline ui-meta">
      <Pill tone="muted">Read only</Pill>
      Your role can't {what}; an admin can.
    </span>
  );
}

/** Initials for the avatar: two letters of the name, or of the email before @. */
export function initials(me: Pick<LabMe, "name" | "email" | "kind">): string {
  if (me.kind === "machine") return "MT";
  if (me.kind === "local") return "LO";
  const words = (me.name ?? "").trim().split(/\s+/).filter(Boolean);
  if (words.length >= 2) return (words[0][0] + words[words.length - 1][0]).toUpperCase();
  const base = words[0] ?? (me.email ?? "?").split("@")[0];
  return base.slice(0, 2).toUpperCase();
}

/** One line for who this is: name, else email; the master token and an open local server by what they are. */
export function label(me: Pick<LabMe, "name" | "email" | "kind">): string {
  if (me.kind === "machine") return "Master token";
  if (me.kind === "local") return "Local (no sign-in)";
  return me.name ?? me.email ?? "Account";
}
