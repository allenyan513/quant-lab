/* The frame of sweetvaluelab's "Terminal" design system: the page content band (PageSection), page head (PageHead), entity head (EntityHead),
 * and tab strip (TabStrip).
 * Source: services/web/components/public-chrome.tsx at quant-trading commit c1f7bab4, which only re-exports
 * components/chrome/page-section.tsx and components/chrome/page-head.tsx; here the content of those two files is merged into one file.
 * Do not edit here: change it in quant-trading, then copy it over.
 * Differences from the original (only these):
 *   1. PublicPage, AppBar, PublicFooter and ProsePage are not copied: the site's top bar has big menus, in-site search and login, the footer is a site map,
 *      and the console needs none of them. The console frame is in src/console/shell.tsx and uses the same classes as here and terminal.css.
 *   2. PageHead's share button (share, ShareButton) and all click tracking (trackAttrs, TabStrip's track parameter) are removed.
 *   3. The site's Link (href) is replaced with react-router's Link (to).
 *   4. Two aria-labels for screen readers are set to English text (Breadcrumb, Tabs).
 */
import type { CSSProperties, ReactNode } from "react";
import { Link } from "react-router-dom";

/* ===== chrome/page-section.tsx ===== */

/** The vertical rhythm, one `.ps-<pad>` class each in globals.css (the padding
 *  values sit beside `.ps` there). */
export type PagePad = "page" | "top" | "body" | "flush" | "bottom";

/** A content band at the page's width — full width, one gutter, capped by --w-page. */
export function PageSection({ pad = "body", as: Tag = "section", style, className, children }: { pad?: PagePad; as?: "section" | "div" | "article" | "header"; style?: CSSProperties; className?: string; children: ReactNode }) {
  return (
    <Tag className={className ? `ps ps-${pad} ${className}` : `ps ps-${pad}`} style={style}>
      {children}
    </Tag>
  );
}

/* ===== chrome/page-head.tsx ===== */
/** Page heads: the H1 + lede of an index or tool page, and the entity header (breadcrumb, identity, big figures, tab strip) of a stock or investor page. */

/* ------------------------------------------------------------- page heads */

/** The public surface's H1. */
export const pageTitleStyle: CSSProperties = {
  fontFamily: "var(--font-display)",
  fontSize: "var(--fs-h1)",
  fontWeight: 800,
  letterSpacing: -1,
  lineHeight: 1.05,
  margin: 0,
};

/** H1 + one-paragraph lede on the left, an optional action on the right. */
export function PageHead({ title, lede, action, crumbs }: { title: ReactNode; lede?: ReactNode; action?: ReactNode; crumbs?: ReactNode }) {
  return (
    <PageSection pad="top" as="header">
      {crumbs}
      <div className="entity-head ph-row">
        <div className="ph-main">
          <h1 className="page-title">{title}</h1>
          {lede && <p className="ph-lede">{lede}</p>}
        </div>
        {action}
      </div>
    </PageSection>
  );
}

/** A secondary action next to a page head: bordered, with an arrow. */
export function HeadAction({ href, children, onClick }: { href: string; children: ReactNode; onClick?: () => void }) {
  return (
    <Link to={href} onClick={onClick} className="hide-mobile head-action">
      {children}
      <span aria-hidden>→</span>
    </Link>
  );
}

export function Breadcrumbs({ items }: { items: { href?: string; label: ReactNode }[] }) {
  return (
    <nav aria-label="Breadcrumb" className="crumbs">
      {items.map((it, i) => (
        <span key={i}>
          {i > 0 && <span aria-hidden>/</span>}
          {it.href ? <Link to={it.href}>{it.label}</Link> : <span className="c-text">{it.label}</span>}
        </span>
      ))}
    </nav>
  );
}

/**
 * The white band at the top of every entity page (a stock, an investor):
 * breadcrumbs, identity on the left, the headline figures on the right, and the
 * tab strip along the bottom edge. Full-bleed white on the grey page.
 */
export function EntityHead({ crumbs, title, meta, figures, tabs }: { crumbs: ReactNode; title: ReactNode; meta?: ReactNode; figures?: ReactNode; tabs: ReactNode }) {
  return (
    <header className="eh">
      <PageSection as="div" pad="flush" className="eh-in">
        {crumbs}
        <div className="entity-head eh-row">
          <div className="eh-id">
            {title}
            {meta && <div className="eh-meta">{meta}</div>}
          </div>
          {figures && <div className="entity-figures">{figures}</div>}
        </div>
        {tabs}
      </PageSection>
    </header>
  );
}

/** One headline figure in an EntityHead: label, big mono number, a sub line. */
export function HeadFigure({ label, value, sub, subTone, valueColor, live }: { label: ReactNode; value: ReactNode; sub?: ReactNode; subTone?: "up" | "down" | "muted" | "warn"; valueColor?: string; live?: { ticker: string; day: string | null } }) {
  return (
    <div className="head-fig" data-live-price={live?.ticker} data-live-price-day={live?.day ?? undefined}>
      <span className="hf-l">{label}</span>
      <span className="num hf-v" style={valueColor === undefined ? undefined : { color: valueColor }}>
        {value}
      </span>
      {sub && (
        <span className={`num hf-s c-${subTone ?? "muted"}`}>
          {sub}
        </span>
      )}
    </div>
  );
}

/** The tab strip under an entity head. Plain anchors: a crawler follows them. */
export function TabStrip({ items }: { items: { href: string; label: ReactNode; count?: number | null; on: boolean; key: string; /** A tab with something featured behind it: a small badge beside the label, this text its tooltip. */ featured?: string }[] }) {
  return (
    <nav aria-label="Tabs" className="x-scroll tab-nav">
      <ul className="tab-strip">
        {items.map((it) => (
          <li key={it.key}>
            <Link
              to={it.href}
              aria-current={it.on ? "page" : undefined}
              className="tab-link"
            >
              {it.label}
              {it.featured && (
                <span title={it.featured} className="tab-feat">
                  featured
                </span>
              )}
              {it.count != null && it.count > 0 && (
                <span className="num tab-count">
                  {it.count}
                </span>
              )}
            </Link>
          </li>
        ))}
      </ul>
    </nav>
  );
}
