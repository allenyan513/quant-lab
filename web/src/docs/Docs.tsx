/** The docs at /docs (2026-12-02, design canvas https://claude.ai/artifact/GxkC1XEcNigqZHanTigDcL; Allen: no separate home,
 * /docs opens the introduction in the same layout). Public like the homepage: no sign-in, no API calls.
 *
 *   left    every page, grouped Start / Tutorials / How it works / Reference, with a search over titles and text
 *   middle  the page (Markdown.tsx), one reading column
 *   right   "On this page": the page's ## headings, the one in view marked
 *
 * At phone width the left list folds behind a "Contents" button and "On this page" is hidden. */
import { useEffect, useMemo, useState } from "react";
import { Link, NavLink, useLocation, useParams } from "react-router-dom";
import { PageSection } from "../design/public-chrome";
import { Pill } from "../design/ui";
import { SiteBar, SiteFooter } from "../site/chrome";
import { PAGES, SECTIONS, pageBySlug, search, stepOf, type DocPage } from "./content";
import { Markdown } from "./Markdown";
import "./docs.css";

const href = (p: DocPage) => `/docs${p.slug ? `/${p.slug}` : ""}`;

export default function Docs() {
  const slug = useParams()["*"] ?? "";
  const page = pageBySlug(slug);
  const { hash } = useLocation();
  const [navOpen, setNavOpen] = useState(false);

  useEffect(() => {
    document.title = page && page.slug ? `${page.title} · QuantLab docs` : "QuantLab docs";
    setNavOpen(false);
    if (hash) document.getElementById(decodeURIComponent(hash.slice(1)))?.scrollIntoView();
    else window.scrollTo(0, 0);
  }, [page, hash]);
  useEffect(() => () => void (document.title = "QuantLab"), []);   // leaving the docs (e.g. a homepage tab): the site's own title again

  return (
    <div className="st">
      <SiteBar sections />
      <main className="st-main">
        <PageSection pad="page" className="dz-shell">
          <button type="button" className="dz-navbtn" aria-expanded={navOpen} onClick={() => setNavOpen((o) => !o)}>
            {navOpen ? "Close contents" : "Contents"}
          </button>
          <Nav current={page} open={navOpen} />
          {page ? <Article page={page} /> : <Missing slug={slug} />}
          {page && <Toc page={page} />}
        </PageSection>
      </main>
      <SiteFooter />
    </div>
  );
}

function Nav({ current, open }: { current?: DocPage; open: boolean }) {
  const [q, setQ] = useState("");
  const hits = useMemo(() => search(q), [q]);
  return (
    <nav className={open ? "dz-nav dz-nav-open" : "dz-nav"} aria-label="All docs pages">
      <label className="dz-search">
        <span className="sr-only">Search the docs</span>
        <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden>
          <circle cx="11" cy="11" r="7" />
          <path d="M20 20l-3.5-3.5" />
        </svg>
        <input type="search" placeholder="Search the docs" value={q} onChange={(e) => setQ(e.target.value)} />
      </label>
      {q.trim() ? (
        <div className="dz-nav-group">
          <p className="dz-nav-h num">{hits.length ? `${hits.length} page${hits.length === 1 ? "" : "s"}` : "Nothing found"}</p>
          {hits.map(({ page, heading }) => (
            <Link key={page.source} to={`${href(page)}${heading ? `#${heading.id}` : ""}`} onClick={() => setQ("")}>
              <span>
                {page.title}
                {heading && <span className="dz-nav-sub">{stepOf(heading.text).rest}</span>}
              </span>
            </Link>
          ))}
        </div>
      ) : (
        SECTIONS.map((s) => {
          const pages = PAGES.filter((p) => p.section === s.key);
          if (!pages.length) return null;
          return (
            <div className="dz-nav-group" key={s.key}>
              <p className="dz-nav-h num">{s.label}</p>
              {pages.map((p) => (
                <NavLink key={p.source} to={href(p)} end aria-current={p === current ? "page" : undefined}>
                  {p.order > 0 && <span className="dz-nav-n num">{p.order}</span>}
                  <span>{p.title}</span>
                </NavLink>
              ))}
            </div>
          );
        })
      )}
    </nav>
  );
}

function Article({ page }: { page: DocPage }) {
  const inSection = PAGES.filter((p) => p.section === page.section);
  const i = PAGES.indexOf(page);
  const prev = PAGES[i - 1];
  const next = PAGES[i + 1];
  const label = SECTIONS.find((s) => s.key === page.section)?.label ?? "";
  return (
    <article className="dz-main" key={page.source}>
      <div className="dz-kind">
        {page.section === "tutorials" ? (
          <Pill tone="accent" mono>{`Tutorial ${page.order} of ${inSection.length}`}</Pill>
        ) : page.section !== "start" ? (
          <Pill tone="muted" mono>{label}</Pill>
        ) : null}
      </div>
      <div className="dz-prose">
        <Markdown page={page} />
      </div>
      <div className="dz-pn">
        {prev ? (
          <Link to={href(prev)}>
            <span className="dz-pn-l">← Previous</span>
            <span className="dz-pn-t">{prev.title}</span>
          </Link>
        ) : <span />}
        {next ? (
          <Link to={href(next)} className="dz-pn-next">
            <span className="dz-pn-l">Next →</span>
            <span className="dz-pn-t">{next.title}</span>
          </Link>
        ) : <span />}
      </div>
      <p className="dz-foot">
        Source <span className="num">{page.source}</span> in the repo
      </p>
    </article>
  );
}

function Toc({ page }: { page: DocPage }) {
  const [active, setActive] = useState<string | null>(null);
  useEffect(() => {
    const els = page.headings.map((h) => document.getElementById(h.id)).filter((e): e is HTMLElement => e !== null);
    if (!els.length || typeof IntersectionObserver === "undefined") return;
    const seen = new Map<string, boolean>();
    const io = new IntersectionObserver(
      (entries) => {
        for (const e of entries) seen.set(e.target.id, e.isIntersecting);
        const first = els.find((el) => seen.get(el.id));
        if (first) setActive(first.id);
      },
      { rootMargin: "-64px 0px -60% 0px" },
    );
    els.forEach((el) => io.observe(el));
    return () => io.disconnect();
  }, [page]);
  if (page.headings.length < 2) return <aside className="dz-toc" />;
  return (
    <aside className="dz-toc" aria-label="On this page">
      <p className="dz-nav-h num">On this page</p>
      {page.headings.map((h) => {
        const { n, rest } = stepOf(h.text);
        return (
          <a key={h.id} href={`#${h.id}`} aria-current={active === h.id ? "true" : undefined}>
            {n ? `${n}  ${rest}` : rest}
          </a>
        );
      })}
      <a href="#top" className="dz-top" onClick={(e) => { e.preventDefault(); window.scrollTo(0, 0); }}>↑ Back to top</a>
    </aside>
  );
}

function Missing({ slug }: { slug: string }) {
  return (
    <article className="dz-main dz-prose">
      <h1 className="page-title dz-h1">No such page</h1>
      <p className="dz-lede">
        There is no docs page at <code className="dz-ic num">/docs/{slug}</code>. Pick one on the left, or start at the <Link className="dz-a" to="/docs">introduction</Link>.
      </p>
    </article>
  );
}
