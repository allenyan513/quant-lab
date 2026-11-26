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
 * Sub-pages (grades "two-version comparison / one stock", the data tabs) stay as in-page TabStrips, not in the sidebar.
 * The parts inside one strategy are also tabs (components/StrategyLayout.tsx).
 */
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { LabMe, Overview, ProductInfo, TeamStrategies } from "../api/types";
import { PageSection } from "../design/public-chrome";
import { Pill } from "../design/ui";
import { productState } from "../lib/grades";
import { strategyPath, useProducts } from "../lib/product";
import { StatusDot } from "./console";
import "../design/side-nav.css";

type Group = { label: string; items: { to: string; label: string }[] };

/** The three sidebar groups (Allen 2026-11-22): overview; strategies; data, factor library and daily runs shared by all strategies.
 * The strategy group first lists the grade products (long-term, short-term; the list comes from the backend products registry), then the strategies everyone registered with `ql new`
 * (2026-11-26; the list is in the database, ordered by registration time). Adding a strategy never needs a change here. Inside a product, grades, versions, research, backtests and runs are tabs at the top of the product page. */
export function groups(products: ProductInfo[], team: TeamStrategies["strategies"] = []): Group[] {
  return [
    { label: "Today", items: [{ to: "/", label: "Overview" }] },
    {
      label: "Strategies",
      items: [
        ...products.map((p) => ({ to: strategyPath(p.key), label: p.title })),
        ...team.map((t) => ({ to: `/strategy/${t.name}`, label: t.title })),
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
  ];
}

/** Which sidebar item a path belongs to: the longest prefix. */
export function sectionOf(pathname: string, all: Group[]): string {
  const items = all.flatMap((g) => g.items).filter((n) => n.to !== "/" && (pathname === n.to || pathname.startsWith(`${n.to}/`)));
  return items.sort((a, b) => b.to.length - a.to.length)[0]?.to ?? "/";
}

/** Status of today's current version -> color of the top bar dot: published = green, failed or conflict = orange-red, the rest (waiting, not started) = amber. */
function dotTone(o: Overview | undefined): "up" | "warn" | "down" | "muted" {
  // the worst among all strategies that have a current version: one bad one makes it red
  const tones = (o?.products ?? []).filter((x) => x.primary).map((x) => productState(x.state).tone);
  if (!tones.length) return "muted";
  if (tones.includes("down")) return "down";
  return tones.every((t) => t === "up") ? "up" : "warn";
}

/** The 56px top bar: wordmark; on the right the status dot plus the current data version (links to the overview), who is signed in, sign out. */
export function AppBar({ onSignOut, overview, me }: { onSignOut?: () => void; overview?: Overview; me?: LabMe }) {
  const ps = (overview?.products ?? []).filter((x) => x.primary);
  return (
    <header className="app-bar">
      <PageSection as="div" pad="flush" className="app-bar-in">
        <Link to="/" className="app-word">
          quant-lab
        </Link>
        <div className="app-spacer" />
        {overview && (
          <Link to="/" className="cx-status" title={ps.map((p) => `${p.product} ${p.as_of} current version ${p.primary}: ${productState(p.state).text}`).join("\n") || undefined}>
            <StatusDot tone={dotTone(overview)} />
            <span className="num ui-meta hide-mobile">Data {overview.data.version ?? "—"}</span>
          </Link>
        )}
        {me && me.kind !== "local" && <Who me={me} />}
        {onSignOut && (
          <button type="button" className="nav-link cx-link" onClick={onSignOut}>
            Sign out
          </button>
        )}
      </PageSection>
    </header>
  );
}

/** Who is signed in: a signed-in person shows their email (admin gets a marker); the master token shows "master token". */
function Who({ me }: { me: LabMe }) {
  const text = me.kind === "machine" ? "Master token" : (me.email ?? me.name ?? me.user_id ?? "");
  return (
    <span className="cx-inline hide-mobile" title={me.kind === "member" ? (me.role === "admin" ? "Admin: can change data" : "Member: read-only") : "Signed in with the master token"}>
      <span className="num ui-meta">{text}</span>
      {me.role === "admin" && <Pill tone="accent">Admin</Pill>}
    </span>
  );
}

export function SideNav() {
  const team = useApi<TeamStrategies>("/team/strategies", { refresh: 300 }).data?.strategies;
  const all = groups(useProducts().data?.products ?? [], team);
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
            <SideNav />
            <div className="pane">{children}</div>
          </div>
        </PageSection>
      </main>
    </>
  );
}
