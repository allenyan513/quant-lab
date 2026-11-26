/** Factor library and research registry, two pages in one file:
 * /factors              factor library (shared by all strategies): the latest ruler result of each factor
 * /s/<strategy>/research     this strategy's research: grouped by name, how many parameter sets were tried */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Factor, Factors, Studies } from "../api/types";
import { DataTable, Load, Pass, RunStatus } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Kpi, Panel, PanelHead, Pill } from "../design/ui";
import { num, signed, time } from "../lib/format";
import { params } from "./Backtests";

export default function Research() {
  const product = useParams().product;
  return (
    <>
      {product ? <PageHead title="Research" lede="Every study run for this strategy: which parameters were tried and how they did" /> : <PageHead title="Factors" lede="Factors shared by all strategies, and each factor's own evaluation result" />}
      <PageSection pad="bottom">
        {product ? (
          <StudyList product={product} />
        ) : (
          <div className="cx-stack">
            <FactorList />
            <PanelHead title="Studies not tied to a strategy" note="Names that match no strategy prefix (see studies in quantlab/sweetvaluelab/products.py)" />
            <StudyList product="-" />
          </div>
        )}
      </PageSection>
    </>
  );
}

function FactorList() {
  const q = useApi<Factors>("/factors");
  return (
    <Load q={q} what="factors">
      {(d) => {
        const ran = d.factors.some((f) => f.latest);
        return (
          <div className="cx-stack-sm">
            {!ran && (
              <div className="cx-banner">
                <Pill tone="muted">None yet</Pill>
                <span>
                  No evaluation results yet: run <code className="num">ql study factor &lt;factor&gt;</code> and results show up here.
                </span>
              </div>
            )}
            <p className="ui-meta">Coverage = share of the universe where the factor is not empty on {d.on ? d.on.slice(0, 10) : "the latest monthly grading date"}.</p>
            <DataTable
              rows={d.factors}
              rowKey={(f) => f.name}
              cols={[
                { key: "name", title: "Factor", width: 170, render: (f) => <span className="num">{f.name}</span> },
                { key: "coverage", title: "Coverage %", num: true, width: 90, render: (f) => num(f.coverage, 1) },
                ...(ran
                  ? [
                      { key: "main", title: "Main metric", num: true, width: 80, render: (f: Factor) => signed(f.latest?.summary?.main), sort: (f: Factor) => f.latest?.summary?.main },
                      { key: "t", title: "t", num: true, width: 64, render: (f: Factor) => num(f.latest?.summary?.main_t), sort: (f: Factor) => f.latest?.summary?.main_t },
                      {
                        key: "passed",
                        title: "Passed",
                        width: 80,
                        render: (f: Factor) => (f.latest?.summary ? <Pass ok={f.latest.summary.passed} /> : <span className="c-muted">—</span>),
                        sort: (f: Factor) => f.latest?.summary?.passed,
                      },
                      {
                        key: "when",
                        title: "Latest",
                        width: 150,
                        render: (f: Factor) => (f.latest ? <Link to={`/studies/${f.latest.run_id}`} className="num c-accent-ink">{time(f.latest.started_at)}</Link> : "—"),
                        sort: (f: Factor) => f.latest?.started_at,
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

function StudyList({ product }: { product: string }) {
  const [name, setName] = useState("");
  const q = useApi<Studies>(`/studies${qs({ name, product })}`);
  return (
    <Load q={q} what="research">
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
            empty={product === "-" ? "None." : "No studies registered for this strategy yet."}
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
