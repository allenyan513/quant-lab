/** Console only, built on Terminal: the console frame.
 *
 * The top bar follows Terminal's PublicPage (quant-trading components/public-chrome.tsx): a 56px white .app-bar holding only the wordmark and
 * a little info on the right (data version, sign out). No footer below: the console is one person's workbench, not a page on a site map.
 *
 * Navigation is on the left (Allen 2026-11-20: "I like the layout with the nav bar on the left"), copied from the frame of the sweetvaluelab ops console (/account/admin):
 * quant-trading c1f7bab4, pages/account/admin/console.tsx lines 228-250 --
 *   <div class="ops"> ... <div class="shell"> <nav class="side"> listed by group (each group a group-label plus some links,
 *   the current page has aria-current="page") <div class="pane">
 * Styles are in src/design/side-nav.css (those few admin.css rules, copied as is). At phone width the sidebar becomes one row of groups that scrolls horizontally.
 * Sub-pages (the data tabs) stay as in-page TabStrips, not in the sidebar.
 */
import { useEffect, useRef, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { LabMe, Overview, TeamStrategies } from "../api/types";
import { PageSection } from "../design/public-chrome";
import { Pill } from "../design/ui";
import { StatusDot } from "./console";
import { initials, label } from "./me";
import "../design/side-nav.css";

/** note: a muted word after the label (a strategy with outputs on: "outputs"); accent: an action, not a page ("+ New strategy");
 * mono: the label is a name in code (a strategy's folder name). */
type Group = { label: string; items: { to: string; label: string; note?: string; accent?: boolean; mono?: boolean }[] };

/** The sidebar groups: overview; strategies; data, factor library and daily runs shared by all strategies; Admin for those with the users permission;
 * and the account.
 * The strategy group lists every strategy from GET /api/team/strategies by its folder name (no display titles since 2026-12-01): the folders in
 * this site's strategies/, those with outputs on marked (outputs.enabled in config.json), a refused config.json flagged. Adding a strategy never
 * needs a change here. */
export function groups(team: TeamStrategies["strategies"] = [], me?: LabMe): Group[] {
  const admin: Group[] = me?.permissions.includes("users") ? [{ label: "Admin", items: [{ to: "/users", label: "Users" }] }] : [];
  return [
    { label: "Today", items: [{ to: "/", label: "Overview" }] },
    {
      label: "Strategies",
      items: [
        ...team.map((t) => ({ to: `/strategy/${t.name}`, label: t.name, note: t.config_error ? "config error" : t.outputs ? "outputs" : undefined, mono: true })),
        { to: "/new-strategy", label: "+ New strategy", accent: true },
      ],
    },
    {
      label: "Shared",
      items: [
        { to: "/data", label: "Data" },
        { to: "/factors", label: "Factors" },
        { to: "/daily", label: "Daily runs" },
      ],
    },
    ...admin,
    { label: "You", items: [{ to: "/account", label: "Account" }] },
  ];
}

/** Which sidebar item a path belongs to: the longest prefix. */
export function sectionOf(pathname: string, all: Group[]): string {
  const items = all.flatMap((g) => g.items).filter((n) => n.to !== "/" && (pathname === n.to || pathname.startsWith(`${n.to}/`)));
  return items.sort((a, b) => b.to.length - a.to.length)[0]?.to ?? "/";
}

/** Today's results -> color of the top bar dot: every live strategy written = green, any failed today = orange-red, otherwise (not written yet) amber. */
function dotTone(o: Overview | undefined): "up" | "warn" | "down" | "muted" {
  const rs = o?.results ?? [];
  if (!rs.length) return "muted";
  if (rs.every((r) => r.written)) return "up";
  const live = new Set(rs.map((r) => r.strategy));
  const failed = (o?.board ?? []).some((c) => live.has(c.product) && c.as_of === o?.as_of && c.state.startsWith("failed"));
  return failed ? "down" : "warn";
}

/** The 56px top bar: wordmark; on the right the status dot plus the current data version (links to the overview), then the user menu. */
export function AppBar({ onSignOut, overview, me }: { onSignOut?: () => void; overview?: Overview; me?: LabMe }) {
  const rs = overview?.results ?? [];
  return (
    <header className="app-bar">
      <PageSection as="div" pad="flush" className="app-bar-in">
        <a href="/" className="app-word" title="quant-lab home">
          quant-lab
        </a>
        <span className="ui-meta hide-mobile">Dashboard</span>
        <div className="app-spacer" />
        {overview && (
          <Link to="/" className="cx-status" title={rs.map((r) => `${r.strategy} ${r.as_of} ${r.version ?? ""}: ${r.written ? "written" : "not written"}`).join("\n") || undefined}>
            <StatusDot tone={dotTone(overview)} />
            <span className="num ui-meta hide-mobile">Data {overview.data.version ?? "—"}</span>
          </Link>
        )}
        {me && <UserMenu me={me} onSignOut={onSignOut} />}
      </PageSection>
    </header>
  );
}

/** The user menu, at the right of the top bar: an avatar with initials and the name; open it for the email, the role, Account and Sign out.
 * Closes on a click elsewhere, on Escape, and when a page is picked. */
export function UserMenu({ me, onSignOut }: { me: LabMe; onSignOut?: () => void }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);
  const path = useLocation().pathname;
  useEffect(() => setOpen(false), [path]);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", away);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", away);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);
  const writes = me.permissions.includes("write");
  return (
    <div className="cx-user" ref={box}>
      <button type="button" className="cx-user-btn" aria-haspopup="menu" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
        <span className="cx-avatar" aria-hidden>
          {initials(me)}
        </span>
        <span className="hide-mobile ui-meta">{label(me)}</span>
      </button>
      {open && (
        <div className="app-menu-pop cx-user-pop" role="menu">
          <div className="cx-user-head">
            <b>{label(me)}</b>
            {me.email && <span className="num ui-meta">{me.email}</span>}
            {me.role && <Pill tone={writes ? "accent" : "muted"}>{me.role}</Pill>}
          </div>
          <Link to="/account" className="app-menu-item" role="menuitem">
            Account
          </Link>
          {onSignOut && (
            <button type="button" className="app-menu-item cx-user-out" role="menuitem" onClick={onSignOut}>
              Sign out
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export function SideNav({ me }: { me?: LabMe }) {
  const team = useApi<TeamStrategies>("/team/strategies", { refresh: 300 }).data?.strategies;
  const all = groups(team, me);
  const active = sectionOf(useLocation().pathname, all);
  return (
    <nav className="side" aria-label="Console sections">
      {all.map((g) => (
        <div key={g.label} className="group">
          <span className="group-label">{g.label}</span>
          {g.items.map((i) => (
            <Link key={i.to} to={i.to} aria-current={i.to === active ? "page" : undefined} style={i.accent ? { color: "var(--accent)" } : undefined}>
              {i.mono ? <span className="num">{i.label}</span> : i.label}
              {i.note && <span className="ui-meta"> · {i.note}</span>}
            </Link>
          ))}
        </div>
      ))}
    </nav>
  );
}

/** Top bar + left nav + page. No footer. */
export function ConsolePage({ children, onSignOut, me }: { children: ReactNode; onSignOut?: () => void; me?: LabMe }) {
  const o = useApi<Overview>("/overview", { refresh: 60 });
  return (
    <>
      <AppBar onSignOut={onSignOut} overview={o.data} me={me} />
      {me?.kind === "local" && (
        <div className="cx-banner">
          <PageSection as="div" pad="flush" className="cx-inline">
            <Pill tone="warn">Open</Pill>
            <span>
              This server checks no sign-in (no <span className="num">QCLAB_NEON_AUTH_URL</span> and no token): everyone is admin here. Only tests and the
              fake-data server run like this.
            </span>
          </PageSection>
        </div>
      )}
      <main className="app-main">
        <PageSection pad="page" className="ops">
          <div className="shell">
            <SideNav me={me} />
            <div className="pane">{children}</div>
          </div>
        </PageSection>
      </main>
    </>
  );
}
