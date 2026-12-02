/** The public site's frame: the top bar (the dashboard's 56px .app-bar, with section links and sign-in actions) and the footer. */
import { useEffect, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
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

export function SiteBar({ sections }: { sections?: boolean }) {
  const signedIn = useSignedIn();
  return (
    <header className="app-bar">
      <PageSection as="div" pad="flush" className="app-bar-in">
        <Link to="/" className="app-word">
          QuantLab
        </Link>
        {sections && (
          <nav className="st-links" aria-label="Sections">
            <a className="nav-link" href="#how">How it works</a>
            <a className="nav-link" href="#platform">Platform</a>
            <a className="nav-link" href="#join">Join</a>
          </nav>
        )}
        <div className="app-spacer" />
        <div className="st-actions">
          <Link className="nav-link" to="/docs">
            Docs
          </Link>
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
