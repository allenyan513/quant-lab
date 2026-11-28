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
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { LabMe, Overview, TeamStrategies } from "../api/types";
import { PageSection } from "../design/public-chrome";
import { Pill } from "../design/ui";
import { StatusDot } from "./console";
import "../design/side-nav.css";

type Group = { label: string; items: { to: string; label: string }[] };

/** The sidebar groups: overview; strategies; data, factor library and daily runs shared by all strategies; Admin for those with the users permission;
 * and the account.
 * The strategy group lists every strategy from GET /api/team/strategies: the ones registered with `ql new` and the live ones
 * (strategies/<name>/config.json with "live": true). Adding a strategy never needs a change here. */
export function groups(team: TeamStrategies["strategies"] = [], me?: LabMe): Group[] {
  const admin: Group[] = me?.permissions.includes("users") ? [{ label: "Admin", items: [{ to: "/users", label: "Users" }] }] : [];
  return [
    { label: "Today", items: [{ to: "/", label: "Overview" }] },
    { label: "Strategies", items: team.map((t) => ({ to: `/strategy/${t.name}`, label: t.title || t.name })) },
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

/** The 56px top bar: wordmark; on the right the status dot plus the current data version (links to the overview), then the account
 * (who is signed in, links to /account) and sign out. */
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
        {me && <Who me={me} />}
        {onSignOut && (
          <button type="button" className="nav-link cx-link" onClick={onSignOut}>
            Sign out
          </button>
        )}
      </PageSection>
    </header>
  );
}

/** The account entry: a signed-in person shows their email and role; the master token "Master token"; a local server "Account". Links to /account. */
function Who({ me }: { me: LabMe }) {
  const text = me.kind === "machine" ? "Master token" : me.kind === "local" ? "Account" : (me.email ?? me.name ?? "Account");
  return (
    <Link to="/account" className="cx-inline nav-link" title="Your account">
      <span className="num ui-meta">{text}</span>
      {me.kind === "member" && me.role && <Pill tone={me.permissions.includes("write") ? "accent" : "muted"}>{me.role}</Pill>}
    </Link>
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
            <Link key={i.to} to={i.to} aria-current={i.to === active ? "page" : undefined}>
              {i.label}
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
