/** Research pages: /features, the feature library (shared by all strategies: each feature's coverage and the latest ruler result), and
 * /studies, every study grouped by name with how many parameter sets were tried. Features is in the sidebar's Data group; Studies is
 * reached from it (2026-12-01; before that one Factors page: /factors and /research redirect to /features). Code: quantlab/features/,
 * GET /api/features. */
import { useState } from "react";
import { Link } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Feature, Features, Studies } from "../api/types";
import { DataTable, Load, Pass, RunStatus } from "../components/console";
import { HeadAction, PageHead, PageSection } from "../design/public-chrome";
import { Kpi, Panel, Pill } from "../design/ui";
import { num, signed, time } from "../lib/format";
import { params } from "../lib/format";

export function FeaturesPage() {
  return (
    <>
      <PageHead
        title="Features"
        action={<HeadAction href="/studies">All studies</HeadAction>}
        lede={
          <>
            Inputs every strategy can read (<code className="num">algorithm.features</code>), how much of the universe each covers, and its latest
            evaluation. Their values are the <Link to="/data" className="c-accent-ink">features table</Link> on Data.
          </>
        }
      />
      <PageSection pad="bottom">
        <FeatureList />
      </PageSection>
    </>
  );
}

export function StudiesPage() {
  return (
    <>
      <PageHead title="Studies" lede="Every study run: which parameters were tried and how they did" />
      <PageSection pad="bottom">
        <StudyList />
      </PageSection>
    </>
  );
}

function FeatureList() {
  const q = useApi<Features>("/features");
  return (
    <Load q={q} what="features">
      {(d) => {
        const ran = d.features.some((f) => f.latest);
        return (
          <div className="cx-stack-sm">
            {!ran && (
              <div className="cx-banner">
                <Pill tone="muted">None yet</Pill>
                <span>
                  No evaluation results yet: run <code className="num">ql admin study feature &lt;name&gt;</code> and results show up here.
                </span>
              </div>
            )}
            <p className="ui-meta">Coverage = share of the universe where the feature is not empty on {d.on ? d.on.slice(0, 10) : "the latest monthly grading date"}.</p>
            <DataTable
              rows={d.features}
              rowKey={(f) => f.name}
              cols={[
                { key: "name", title: "Feature", width: 170, render: (f) => <span className="num">{f.name}</span> },
                { key: "coverage", title: "Coverage %", num: true, width: 90, render: (f) => num(f.coverage, 1) },
                ...(ran
                  ? [
                      { key: "main", title: "Main metric", num: true, width: 80, render: (f: Feature) => signed(f.latest?.summary?.main), sort: (f: Feature) => f.latest?.summary?.main },
                      { key: "t", title: "t", num: true, width: 64, render: (f: Feature) => num(f.latest?.summary?.main_t), sort: (f: Feature) => f.latest?.summary?.main_t },
                      {
                        key: "passed",
                        title: "Passed",
                        width: 80,
                        render: (f: Feature) => (f.latest?.summary ? <Pass ok={f.latest.summary.passed} /> : <span className="c-muted">—</span>),
                        sort: (f: Feature) => f.latest?.summary?.passed,
                      },
                      {
                        key: "when",
                        title: "Latest",
                        width: 150,
                        render: (f: Feature) => (f.latest ? <Link to={`/studies/${f.latest.run_id}`} className="num c-accent-ink">{time(f.latest.started_at)}</Link> : "—"),
                        sort: (f: Feature) => f.latest?.started_at,
                      },
                    ]
                  : []),
                { key: "source", title: "Source", width: 220, wrap: true },
                { key: "note", title: "Difference from old definition", sort: false, wrap: true, color: "var(--muted)", render: (f) => <span className="cx-note">{f.note}</span> },
              ]}
            />
          </div>
        );
      }}
    </Load>
  );
}

function StudyList() {
  const [name, setName] = useState("");
  const q = useApi<Studies>(`/studies${qs({ name })}`);
  return (
    <Load q={q} what="studies">
      {(d) => (
        <div className="cx-stack">
          {d.groups.length > 0 && (
            <div className="cards-grid cx-stack">
              {d.groups.map((g) => (
                <button key={g.name} type="button" className="cx-pick" aria-pressed={name === g.name} onClick={() => setName(name === g.name ? "" : g.name)}>
                  <Panel className="ui-tile">
                    <Kpi label={g.name} value={`${g.trials} param sets`} sub={`${g.runs} runs · latest ${time(g.latest)}`} />
                  </Panel>
                </button>
              ))}
            </div>
          )}
          <DataTable
            rows={d.studies}
            rowKey={(s) => s.run_id}
            empty="No studies yet. Run ql admin study … on your machine; it shows up here when done."
            cols={[
              { key: "started_at", title: "Started", render: (s) => <Link to={`/studies/${s.run_id}`} className="num c-accent-ink">{time(s.started_at)}</Link> },
              { key: "name", title: "Name", render: (s) => <span className="num">{s.name}</span> },
              { key: "params", title: "Parameters", render: (s) => <span className="num">{params(s.params)}</span>, sort: false },
              { key: "status", title: "Status", render: (s) => <RunStatus status={s.status} /> },
              { key: "main", title: "Main metric", num: true, render: (s) => signed(s.summary?.main), sort: (s) => s.summary?.main },
              { key: "main_t", title: "t", num: true, render: (s) => num(s.summary?.main_t), sort: (s) => s.summary?.main_t },
              { key: "passed", title: "Passed", render: (s) => (s.summary && "passed" in s.summary ? <Pass ok={s.summary.passed} /> : "—"), sort: false },
            ]}
          />
        </div>
      )}
    </Load>
  );
}
