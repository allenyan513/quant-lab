/** 研究：因子库（每个因子最近一次上尺子的结果）和研究的登记（按名字分组，试过几组参数）。 */
import { useState } from "react";
import { Link } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Factors, Studies } from "../api/types";
import { Table } from "../components/Table";
import { Load } from "../components/states";
import { PageHead, Pass, RunStatus, Seg } from "../components/ui";
import { num, signed, time } from "../lib/format";
import { params } from "./Backtests";

export default function Research() {
  const [view, setView] = useState<"factors" | "studies">("factors");
  return (
    <>
      <PageHead title="研究" sub="因子在尺子上的结果和每一次研究的登记。研究在 QuantBook / ql study 里做，这里只看结果" />
      <div className="toolbar">
        <Seg value={view} onChange={setView} options={[{ value: "factors", label: "因子库" }, { value: "studies", label: "研究的登记" }]} />
      </div>
      {view === "factors" ? <FactorList /> : <StudyList />}
    </>
  );
}

function FactorList() {
  const q = useApi<Factors>("/factors");
  return (
    <Load q={q}>
      {(d) => (
        <div className="stack">
          <div className="meta">覆盖率 = {d.on ? d.on.slice(0, 10) : "最新的月度评级日"}上，股票池里这个因子不为空的比例。尺子的结果来自最近一次 ql study factor。</div>
          <div className="panel flush">
            <Table
              rows={d.factors}
              rowKey={(f) => f.name}
              cols={[
                { key: "name", title: "因子", render: (f) => <code>{f.name}</code> },
                { key: "source", title: "出处", className: "wrap" },
                { key: "note", title: "和旧定义的差别", sort: false, className: "wrap", render: (f) => <span className="meta">{f.note}</span> },
                { key: "coverage", title: "覆盖率 %", num: true, render: (f) => num(f.coverage, 1) },
                { key: "main", title: "主指标", num: true, render: (f) => signed(f.latest?.summary?.main), sort: (f) => f.latest?.summary?.main },
                { key: "t", title: "t", num: true, render: (f) => num(f.latest?.summary?.main_t), sort: (f) => f.latest?.summary?.main_t },
                { key: "passed", title: "过线", render: (f) => (f.latest?.summary ? <Pass ok={f.latest.summary.passed} /> : <span className="muted nowrap">没上过尺子</span>), sort: (f) => f.latest?.summary?.passed },
                { key: "when", title: "最近一次", render: (f) => (f.latest ? <Link to={`/research/studies/${f.latest.run_id}`} className="num">{time(f.latest.started_at)}</Link> : "—"), sort: (f) => f.latest?.started_at },
              ]}
            />
          </div>
        </div>
      )}
    </Load>
  );
}

function StudyList() {
  const [name, setName] = useState("");
  const q = useApi<Studies>(`/studies${qs({ name })}`);
  return (
    <Load q={q}>
      {(d) => (
        <div className="stack">
          <div className="row">
            {d.groups.map((g) => (
              <button key={g.name} className={`panel tile ${name === g.name ? "selected" : ""}`} style={{ textAlign: "left", flex: "0 1 220px" }} onClick={() => setName(name === g.name ? "" : g.name)}>
                <div className="label">{g.name}</div>
                <div className="value num">{g.trials}</div>
                <div className="note">
                  组参数 · {g.runs} 次 · 最近 {time(g.latest)}
                </div>
              </button>
            ))}
          </div>
          <div className="panel flush">
            <Table
              rows={d.studies}
              rowKey={(s) => s.run_id}
              empty="还没有研究的登记（ql study factor / ql study baseline 会登记）。"
              cols={[
                { key: "started_at", title: "开始", render: (s) => <Link to={`/research/studies/${s.run_id}`} className="num">{time(s.started_at)}</Link> },
                { key: "name", title: "名字" },
                { key: "params", title: "参数", render: (s) => <code>{params(s.params)}</code>, sort: false },
                { key: "status", title: "状态", render: (s) => <RunStatus status={s.status} /> },
                { key: "main", title: "主指标", num: true, render: (s) => signed(s.summary?.main), sort: (s) => s.summary?.main },
                { key: "main_t", title: "t", num: true, render: (s) => num(s.summary?.main_t), sort: (s) => s.summary?.main_t },
                { key: "passed", title: "过线", render: (s) => (s.summary && "passed" in s.summary ? <Pass ok={s.summary.passed} /> : "—"), sort: false },
              ]}
            />
          </div>
        </div>
      )}
    </Load>
  );
}
