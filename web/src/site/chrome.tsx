/** The public site's frame: the top bar (the dashboard's 56px .app-bar, with section links and sign-in actions) and the footer. */
import { useEffect, useState, type ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { getToken } from "../api/client";
import { PageSection } from "../design/public-chrome";
import { DASHBOARD, getJwt } from "../lib/auth";
import "./site.css";

/** Signed in already? Then the top bar offers the dashboard instead of sign-in. Asks Neon once (getJwt caches and backs off for a minute when there is no session). */
export function useSignedIn(): boolean {
  const [yes, setYes] = useState(() => Boolean(getToken()));
  useEffect(() => {
    let live = true;
    void getJwt().then((r) => live && "token" in r && setYes(true));
    return () => {
      live = false;
    };
  }, []);
  return yes;
}

/** The homepage's sections, then the docs: one group of tabs, the same on the homepage and on /docs. Off the homepage a
 *  section link goes to "/#how" (Home scrolls to it). At phone width only Docs stays (site.css). */
const SECTIONS = [
  { id: "how", label: "How it works" },
  { id: "platform", label: "Platform" },
  { id: "join", label: "Join" },
];

export function SiteBar({ sections }: { sections?: boolean }) {
  const signedIn = useSignedIn();
  const { pathname } = useLocation();
  const home = pathname === "/";
  const inDocs = pathname === "/docs" || pathname.startsWith("/docs/");
  return (
    <header className="app-bar">
      <PageSection as="div" pad="flush" className="app-bar-in">
        <Link to="/" className="app-word">
          QuantLab
        </Link>
        {sections && (
          <nav className="st-links" aria-label="Sections">
            {SECTIONS.map((s) =>
              home ? (
                <a key={s.id} className="nav-link st-anchor" href={`#${s.id}`}>{s.label}</a>
              ) : (
                <Link key={s.id} className="nav-link st-anchor" to={`/#${s.id}`}>{s.label}</Link>
              ),
            )}
            <Link className="nav-link" to="/docs" aria-current={inDocs ? "page" : undefined}>
              Docs
            </Link>
          </nav>
        )}
        <div className="app-spacer" />
        <div className="st-actions">
          {signedIn ? (
            <a className="st-btn st-btn-primary" href={DASHBOARD}>
              Open dashboard
            </a>
          ) : (
            <>
              <Link className="nav-link" to="/login">
                Sign in
              </Link>
              <Link className="st-btn st-btn-primary st-signup" to="/signup">
                Create account
              </Link>
            </>
          )}
        </div>
      </PageSection>
    </header>
  );
}

export function SiteFooter() {
  return (
    <footer className="st-foot">
      <PageSection as="div" pad="flush" className="st-foot-in">
        <span className="app-word">QuantLab</span>
        <span>A quant research lab on point-in-time US equity data.</span>
        <span className="app-spacer" />
        <a href={DASHBOARD}>Dashboard</a>
        <Link to="/docs">Docs</Link>
        <Link to="/login">Sign in</Link>
        <Link to="/signup">Create account</Link>
        <a href="https://sweetvaluelab.com" rel="noopener">sweetvaluelab.com</a>
        <span className="num">© {new Date().getFullYear()} QuantLab</span>
      </PageSection>
    </footer>
  );
}

/** Top bar + page + footer. */
export function SitePage({ children, sections, footer = true }: { children: ReactNode; sections?: boolean; footer?: boolean }) {
  return (
    <div className="st">
      <SiteBar sections={sections} />
      <main className="st-main">{children}</main>
      {footer && <SiteFooter />}
    </div>
  );
}
