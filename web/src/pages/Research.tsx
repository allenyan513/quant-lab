/** 研究：因子库（每个因子最近一次上尺子的结果）和研究的登记（按名字分组，试过几组参数）。
 *  两个分页用地址的 #（/research#studies），刷新后还在同一页。 */
import { useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Factor, Factors, Studies } from "../api/types";
import { DataTable, Load, Pass, RunStatus } from "../components/console";
import { PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { Kpi, Panel, Pill } from "../design/ui";
import { num, signed, time } from "../lib/format";
import { params } from "./Backtests";

export default function Research() {
  const studies = useLocation().hash === "#studies";
  return (
    <>
      <PageHead title="研究" lede="每个因子在尺子上的结果，和每一次研究的记录" />
      <PageSection pad="flush">
        <TabStrip
          items={[
            { key: "factors", href: "/research", label: "因子库", on: !studies },
            { key: "studies", href: "/research#studies", label: "研究的登记", on: studies },
          ]}
        />
      </PageSection>
      <PageSection pad="bottom">{studies ? <StudyList /> : <FactorList />}</PageSection>
    </>
  );
}

function FactorList() {
  const q = useApi<Factors>("/factors");
  return (
    <Load q={q} what="因子">
      {(d) => {
        const ran = d.factors.some((f) => f.latest);
        return (
          <div className="cx-stack-sm">
            {!ran && (
              <div className="cx-banner">
                <Pill tone="muted">还没有</Pill>
                <span>
                  还没有尺子的结果：运行 <code className="num">ql study factor &lt;因子&gt;</code>，结果会出现在这里。
                </span>
              </div>
            )}
            <p className="ui-meta">覆盖率 = {d.on ? d.on.slice(0, 10) : "最新的月度评级日"}上，股票池里这个因子不为空的比例。</p>
            <DataTable
              rows={d.factors}
              rowKey={(f) => f.name}
              cols={[
                { key: "name", title: "因子", width: 170, render: (f) => <span className="num">{f.name}</span> },
                { key: "coverage", title: "覆盖率 %", num: true, width: 90, render: (f) => num(f.coverage, 1) },
                ...(ran
                  ? [
                      { key: "main", title: "主指标", num: true, width: 80, render: (f: Factor) => signed(f.latest?.summary?.main), sort: (f: Factor) => f.latest?.summary?.main },
                      { key: "t", title: "t", num: true, width: 64, render: (f: Factor) => num(f.latest?.summary?.main_t), sort: (f: Factor) => f.latest?.summary?.main_t },
                      {
                        key: "passed",
                        title: "过线",
                        width: 80,
                        render: (f: Factor) => (f.latest?.summary ? <Pass ok={f.latest.summary.passed} /> : <span className="c-muted">—</span>),
                        sort: (f: Factor) => f.latest?.summary?.passed,
                      },
                      {
                        key: "when",
                        title: "最近一次",
                        width: 150,
                        render: (f: Factor) => (f.latest ? <Link to={`/research/studies/${f.latest.run_id}`} className="num c-accent-ink">{time(f.latest.started_at)}</Link> : "—"),
                        sort: (f: Factor) => f.latest?.started_at,
                      },
                    ]
                  : []),
                { key: "source", title: "出处", width: 220, wrap: true },
                { key: "note", title: "和旧定义的差别", sort: false, wrap: true, color: "var(--muted)", render: (f) => <span className="cx-note">{f.note}</span> },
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
    <Load q={q} what="研究">
      {(d) => (
        <div className="cx-stack">
          {d.groups.length > 0 && (
            <div className="cards-grid cx-stack">
              {d.groups.map((g) => (
                <button key={g.name} type="button" className="cx-pick" aria-pressed={name === g.name} onClick={() => setName(name === g.name ? "" : g.name)}>
                  <Panel className="ui-tile">
                    <Kpi label={g.name} value={`${g.trials} 组参数`} sub={`${g.runs} 次 · 最近 ${time(g.latest)}`} />
                  </Panel>
                </button>
              ))}
            </div>
          )}
          <DataTable
            rows={d.studies}
            rowKey={(s) => s.run_id}
            empty="还没有研究的登记（ql study factor / ql study baseline 会登记）。"
            cols={[
              { key: "started_at", title: "开始", render: (s) => <Link to={`/research/studies/${s.run_id}`} className="num c-accent-ink">{time(s.started_at)}</Link> },
              { key: "name", title: "名字", render: (s) => <span className="num">{s.name}</span> },
              { key: "params", title: "参数", render: (s) => <span className="num">{params(s.params)}</span>, sort: false },
              { key: "status", title: "状态", render: (s) => <RunStatus status={s.status} /> },
              { key: "main", title: "主指标", num: true, render: (s) => signed(s.summary?.main), sort: (s) => s.summary?.main },
              { key: "main_t", title: "t", num: true, render: (s) => num(s.summary?.main_t), sort: (s) => s.summary?.main_t },
              { key: "passed", title: "过线", render: (s) => (s.summary && "passed" in s.summary ? <Pass ok={s.summary.passed} /> : "—"), sort: false },
            ]}
          />
        </div>
      )}
    </Load>
  );
}
