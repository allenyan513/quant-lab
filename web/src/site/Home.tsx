/** The homepage (lab.sweetvaluelab.com/): what QuantLab is, how the work flows, what the platform holds, and how to join.
 * Structure follows the TideCount landing page (the_coastal_coders, tidecount/web/src/Landing.tsx): hero with a product picture, a facts strip,
 * steps, a feature grid, a call to join. Everything is static: the page is public and every API needs a signed-in account.
 * Each statement is true by how the platform works (README.md, CLAUDE.md); nothing here is a measured result. */
import { useEffect } from "react";
import { Link, useLocation } from "react-router-dom";
import { PageSection } from "../design/public-chrome";
import { Pill } from "../design/ui";
import { DASHBOARD } from "../lib/auth";
import { SitePage } from "./chrome";

const FACTS: [string, string][] = [
  ["1", "copy of the data, in one bucket: every teammate reads the same prices, statements and market caps"],
  ["0", "peeks into the future: research and strategies only see rows that were knowable on the day"],
  ["4", "steps in every strategy, the QuantConnect way: alpha, portfolio, risk, execution"],
  ["Daily", "after the close: the pipeline updates the data, checks it, and each live strategy writes its result"],
];

const STEPS = [
  { title: "Data", text: "Daily prices, statements and market caps from FMP, versioned and checked every day. Suspect values are reviewed by hand before a version is released." },
  { title: "Research", text: "A shared feature library and studies on top of it. Bring your own data in data/mine/ with the day each row became known." },
  { title: "Backtest", text: "Write the strategy in Python with QuantConnect's API and run it on your laptop. Every run is registered and its equity curve uploaded." },
  { title: "Daily result", text: "A live strategy writes one result file per trading day. It is published once and never rewritten." },
];

const FEATURES = [
  { title: "Point-in-time data", text: "Every read goes through DataPortal, which returns only what was known at “now”.", code: "DataPortal(store, as_of)" },
  { title: "Reviewed, versioned data", text: "Blocking checks stop a bad update; suspect market caps and prices wait for a person's verdict.", code: "ql admin data check" },
  { title: "Feature library and studies", text: "Features are code with tests; each study records what it found and on which data version.", code: "quantlab/features/" },
  { title: "A QuantConnect-style engine", text: "The same classes and four-step framework as LEAN, written from scratch and open to change.", code: "ql backtest run <strategy>" },
  { title: "Comparable backtests", text: "Annual return, Sharpe and drawdown for every run, overlaid on one chart. Runs on a changed engine are flagged.", code: "ql new <strategy>" },
  { title: "A pipeline that reports in", text: "Cloud Scheduler starts it after the close; a missing result or a failed check sends an email.", code: "/dashboard/pipeline" },
];

const ROLES = [
  { name: "Member", tone: "muted" as const, text: "Every page of the dashboard: data, features, studies, backtests, the pipeline and results." },
  { name: "Admin", tone: "accent" as const, text: "Also records data verdicts and handles issues, and manages accounts and roles on the Users page." },
];

/** A drawing of the dashboard's overview: its frame and what it lists, no live numbers. */
function ProductShot() {
  return (
    <div className="st-shot" aria-hidden>
      <div className="st-shot-bar">
        <i />
        <i />
        <i />
        <span>lab.sweetvaluelab.com/dashboard</span>
      </div>
      <div className="st-shot-body">
        <div className="st-shot-side">
          <b>Today</b>
          <span aria-current="page">Overview</span>
          <b>Strategies</b>
          <span>long_12m</span>
          <span>short_7d</span>
          <b>Data</b>
          <span>Data</span>
          <span>Features</span>
          <b>System</b>
          <span>Pipeline</span>
        </div>
        <div className="st-shot-pane">
          <div className="st-shot-line">
            <span>Data update</span>
            <Pill tone="up">Released</Pill>
          </div>
          <div className="st-shot-line">
            <span>Data checks</span>
            <Pill tone="up">Passed</Pill>
          </div>
          <div className="st-shot-line">
            <span className="num">long_12m</span>
            <Pill tone="up">Written</Pill>
          </div>
          <div className="st-shot-line">
            <span className="num">short_7d</span>
            <Pill tone="warn">Running</Pill>
          </div>
          <svg className="st-curve" viewBox="0 0 300 96" preserveAspectRatio="none">
            <path d="M0 80 C 30 76, 50 70, 75 64 S 120 66, 150 52 S 200 40, 225 34 S 270 22, 300 14" fill="none" stroke="var(--accent)" strokeWidth="2" />
            <path d="M0 80 C 30 76, 50 70, 75 64 S 120 66, 150 52 S 200 40, 225 34 S 270 22, 300 14 L 300 96 L 0 96 Z" fill="var(--accent-soft)" opacity="0.6" />
          </svg>
        </div>
      </div>
    </div>
  );
}

function Head({ eyebrow, title, text }: { eyebrow: string; title: string; text?: string }) {
  return (
    <div className="st-head">
      <p className="st-eyebrow">{eyebrow}</p>
      <h2>{title}</h2>
      {text && <p>{text}</p>}
    </div>
  );
}

export default function Home() {
  const { hash } = useLocation();
  useEffect(() => {
    if (hash) document.getElementById(hash.slice(1))?.scrollIntoView();   // "/#how" from the docs' top bar
  }, [hash]);
  return (
    <SitePage sections>
      <section className="st-hero">
        <PageSection as="div" pad="flush" className="st-hero-in">
          <div className="st-col">
            <p className="st-eyebrow">Quant research lab · US equities</p>
            <h1>Research, backtest and run stock strategies in one lab</h1>
            <p className="st-lede">
              QuantLab is a research platform on point-in-time market data. Write strategies the QuantConnect way, backtest them on your laptop, and
              every live strategy publishes one result each trading day.
            </p>
            <div className="st-row">
              <Link className="st-btn st-btn-primary st-btn-lg" to="/signup">
                Create an account
              </Link>
              <a className="st-btn st-btn-lg" href={DASHBOARD}>
                Open the dashboard
              </a>
            </div>
          </div>
          <ProductShot />
        </PageSection>
      </section>

      <section className="st-facts" aria-label="QuantLab in four numbers">
        {FACTS.map(([n, label]) => (
          <div key={label}>
            <b className="num">{n}</b>
            <span>{label}</span>
          </div>
        ))}
      </section>

      <PageSection as="section" pad="flush" className="st-section">
        <div id="how" />
        <Head eyebrow="How it works" title="From raw data to a daily result" text="Four steps, one shared copy of everything: what one teammate builds, the others can read, test and compare." />
        <ol className="st-steps">
          {STEPS.map((s, i) => (
            <li key={s.title}>
              <span className="num">0{i + 1}</span>
              <b>{s.title}</b>
              <p>{s.text}</p>
            </li>
          ))}
        </ol>
      </PageSection>

      <PageSection as="section" pad="flush" className="st-section">
        <div id="platform" />
        <Head eyebrow="The platform" title="What is already built" text="The parts a strategy needs, kept in one repository and one database, each with tests." />
        <div className="st-cards">
          {FEATURES.map((f) => (
            <div key={f.title}>
              <b>{f.title}</b>
              <p>{f.text}</p>
              <code>{f.code}</code>
            </div>
          ))}
        </div>
      </PageSection>

      <PageSection as="section" pad="flush" className="st-section">
        <div id="join" />
        <div className="st-join">
          <div className="st-col">
            <Head eyebrow="Join the lab" title="Sign up with Google or an email address" text="Your account opens the dashboard at once. Production data stays read-only for everyone; only the pipeline writes it." />
            <div className="st-row">
              <Link className="st-btn st-btn-primary st-btn-lg" to="/signup">
                Create an account
              </Link>
              <Link className="st-btn st-btn-lg" to="/login">
                Sign in
              </Link>
            </div>
          </div>
          <ul className="st-roles">
            {ROLES.map((r) => (
              <li key={r.name}>
                <Pill tone={r.tone}>{r.name}</Pill>
                <div>
                  <b>{r.name === "Member" ? "Everyone who signs up" : "Given by an admin"}</b>
                  <p>{r.text}</p>
                </div>
              </li>
            ))}
          </ul>
        </div>
      </PageSection>
    </SitePage>
  );
}
