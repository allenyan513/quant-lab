/** Console only, built on Terminal: the console frame.
 *
 * The top bar follows Terminal's PublicPage (quant-trading components/public-chrome.tsx): a 56px white .app-bar holding only the wordmark and
 * a little info on the right (the status dot and data version); the user menu is at the bottom of the sidebar. No footer below: the console is one person's workbench, not a page on a site map.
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

/** accent: an action, not a page ("+ New strategy"); mono: the label is a name in code (a strategy's folder name). */
type Group = { label: string; items: { to: string; label: string; accent?: boolean; mono?: boolean }[] };

/** The sidebar holds only places to work (Allen 2026-12-01): today's overview, the strategies, Data (the data with its checks, review
 * and securities in tabs, and the features computed from it) and System (2026-12-03: Pipeline, the nightly jobs and their records; Users,
 * only with the users permission). Who you are (Account, sign out) is the menu at the bottom of the sidebar, not a group.
 * Studies are not listed: they are reached from the Features page (each feature's latest study, "All studies").
 * The strategy group lists every strategy from GET /api/team/strategies by its folder name alone (no display titles, no marks; Allen 2026-12-01):
 * the folders in this site's strategies/. Adding a strategy never needs a change here. */
export function groups(team: TeamStrategies["strategies"] = [], canUsers = false): Group[] {
  return [
    { label: "Today", items: [{ to: "/", label: "Overview" }] },
    {
      label: "Strategies",
      items: [
        ...team.map((t) => ({ to: `/strategy/${t.name}`, label: t.name, mono: true })),
        { to: "/new-strategy", label: "+ New strategy", accent: true },
      ],
    },
    {
      label: "Data",
      items: [
        { to: "/data", label: "Data" },
        { to: "/features", label: "Features" },
      ],
    },
    {
      label: "System",
      items: [{ to: "/pipeline", label: "Pipeline" }, ...(canUsers ? [{ to: "/users", label: "Users" }] : [])],
    },
  ];
}

/** Pages not in the sidebar that belong to an item in it. */
const UNDER: Record<string, string> = { "/studies": "/features" };

/** Which sidebar item a path belongs to: the longest prefix. */
export function sectionOf(pathname: string, all: Group[]): string {
  const path = Object.entries(UNDER).reduce((p, [from, to]) => (p === from || p.startsWith(`${from}/`) ? to : p), pathname);
  const items = all.flatMap((g) => g.items).filter((n) => n.to !== "/" && (path === n.to || path.startsWith(`${n.to}/`)));
  return items.sort((a, b) => b.to.length - a.to.length)[0]?.to ?? (path === "/" ? "/" : "");
}

/** Today's result files -> color of the top bar dot: every strategy with outputs written = green, any failed today = orange-red,
 * otherwise (not written yet) amber; no strategy with outputs = grey. */
function dotTone(o: Overview | undefined): "up" | "warn" | "down" | "muted" {
  const rs = (o?.strategies ?? []).filter((s) => s.outputs.enabled);
  if (!rs.length) return "muted";
  if (rs.every((s) => s.outputs.state === "written")) return "up";
  return rs.some((s) => s.outputs.state === "failed") ? "down" : "warn";
}

/** The 56px top bar: wordmark; on the right the status dot plus the current data version (links to the overview). The user menu is at
 * the bottom of the sidebar (2026-12-01); at phone width, where the sidebar is one scrolling row, it shows here instead (CSS picks one). */
export function AppBar({ overview, me, onSignOut }: { overview?: Overview; me?: LabMe; onSignOut?: () => void }) {
  const rs = (overview?.strategies ?? []).filter((s) => s.outputs.enabled);
  return (
    <header className="app-bar">
      <PageSection as="div" pad="flush" className="app-bar-in">
        <a href="/" className="app-word" title="QuantLab home">
          QuantLab
        </a>
        <span className="ui-meta hide-mobile">Dashboard</span>
        <div className="app-spacer" />
        {overview && (
          <Link to="/" className="cx-status" title={rs.map((s) => `${s.name} ${overview?.as_of}: ${s.outputs.state}`).join("\n") || undefined}>
            <StatusDot tone={dotTone(overview)} />
            <span className="num ui-meta hide-mobile">Data {overview.data.version ?? "—"}</span>
          </Link>
        )}
        {me && <UserMenu me={me} onSignOut={onSignOut} place="bar" />}
      </PageSection>
    </header>
  );
}

/** The user menu, pinned to the bottom of the sidebar like most dashboards (Allen 2026-12-01; before that at the right of the top bar):
 * an avatar with initials and the name; it opens upward with the email, the role, Account (profile, password, sessions) and Sign out.
 * It is about "me"; Users moved to the System group (2026-12-03). Closes on a click elsewhere, on Escape, and when a page is picked. */
export function UserMenu({ me, onSignOut, place = "side" }: { me: LabMe; onSignOut?: () => void; place?: "side" | "bar" }) {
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
    <div className={place === "side" ? "cx-user cx-side-user" : "cx-user cx-bar-user"} ref={box}>
      <button
        type="button"
        className="cx-user-btn"
        aria-haspopup="menu"
        aria-expanded={open}
        data-current={path === "/account" ? "" : undefined}
        onClick={() => setOpen((o) => !o)}
      >
        <span className="cx-avatar" aria-hidden>
          {initials(me)}
        </span>
        <span className="cx-user-name">{label(me)}</span>
      </button>
      {open && (
        <div className="app-menu-pop cx-user-pop" role="menu">
          <div className="cx-user-head">
            <b>{label(me)}</b>
            {me.email && <span className="num ui-meta">{me.email}</span>}
            {me.role && <Pill tone={writes ? "accent" : "muted"}>{me.role}</Pill>}
          </div>
          <Link to="/account" className="app-menu-item" role="menuitem">
            Account and password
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

export function SideNav({ me, onSignOut }: { me?: LabMe; onSignOut?: () => void }) {
  const team = useApi<TeamStrategies>("/team/strategies", { refresh: 300 }).data?.strategies;
  const all = groups(team, !!me?.permissions.includes("users"));
  const active = sectionOf(useLocation().pathname, all);
  return (
    <nav className="side" aria-label="Console sections">
      <div className="cx-side-groups">
        {all.map((g) => (
          <div key={g.label} className="group">
            <span className="group-label">{g.label}</span>
            {g.items.map((i) => (
              <Link
                key={i.to}
                to={i.to}
                title={i.mono ? i.label : undefined}
                aria-current={i.to === active ? "page" : undefined}
                style={i.accent ? { color: "var(--accent)" } : undefined}
              >
                {i.mono ? <span className="num">{i.label}</span> : i.label}
              </Link>
            ))}
          </div>
        ))}
      </div>
      {me && <UserMenu me={me} onSignOut={onSignOut} />}
    </nav>
  );
}

/** Top bar + left nav + page. No footer. */
export function ConsolePage({ children, onSignOut, me }: { children: ReactNode; onSignOut?: () => void; me?: LabMe }) {
  const o = useApi<Overview>("/overview", { refresh: 60 });
  return (
    <>
      <AppBar overview={o.data} me={me} onSignOut={onSignOut} />
      {me?.kind === "local" && (
        <div className="cx-banner">
          <PageSection as="div" pad="flush" className="cx-inline">
            <Pill tone="warn">Open</Pill>
            <span>
              This server checks no sign-in (no <span className="num">QUANTLAB_NEON_AUTH_URL</span> and no token): everyone is admin here. Only local servers run like
              this: tests, the fake-data server, or a local site started without the sign-in address. The production site always signs in.
            </span>
          </PageSection>
        </div>
      )}
      <main className="app-main">
        <PageSection pad="page" className="ops">
          <div className="shell">
            <SideNav me={me} onSignOut={onSignOut} />
            <div className="pane">{children}</div>
          </div>
        </PageSection>
      </main>
    </>
  );
}
