/** 回测列表：可按名字、状态筛选，勾几个去对比。 */
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Backtests as B } from "../api/types";
import { Table } from "../components/Table";
import { Load } from "../components/states";
import { PageHead, Pass, RunStatus } from "../components/ui";
import { duration, num, signed, time } from "../lib/format";

type Row = B["backtests"][number];

export function params(p: Record<string, unknown>): string {
  const s = Object.entries(p).map(([k, v]) => `${k}=${v}`).join(" ");
  return s || "（默认）";
}

export default function Backtests() {
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const name = sp.get("name") ?? "";
  const status = sp.get("status") ?? "";
  const q = useApi<B>(`/backtests${qs({ name, status, before: sp.get("before") })}`, { refresh: 15 });
  const [picked, setPicked] = useState<string[]>([]);
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  return (
    <>
      <PageHead title="回测" sub="每次回测一个运行目录；列表来自实验登记">
        <button disabled={picked.length < 2} onClick={() => nav(`/backtests/compare?ids=${picked.join(",")}`)}>
          对比勾选的 {picked.length || ""}
        </button>
        <Link to="/backtests/new" className="btn primary">
          新建回测
        </Link>
      </PageHead>
      <div className="toolbar">
        <label className="field">
          名字
          <select value={name} onChange={(e) => nav(`/backtests${qs({ name: e.target.value, status })}`)}>
            <option value="">全部</option>
            {(q.data?.names ?? []).map((n) => (
              <option key={n}>{n}</option>
            ))}
          </select>
        </label>
        <label className="field">
          状态
          <select value={status} onChange={(e) => nav(`/backtests${qs({ name, status: e.target.value })}`)}>
            {["", "queued", "running", "completed", "failed"].map((s) => (
              <option key={s} value={s}>
                {s || "全部"}
              </option>
            ))}
          </select>
        </label>
      </div>
      <Load q={q} rows={8}>
        {(d) => (
          <div className="panel flush">
            <Table<Row>
              rows={d.backtests}
              rowKey={(r) => r.run_id}
              empty={
                <>
                  还没有回测。<Link to="/backtests/new">新建一个</Link>
                </>
              }
              cols={[
                {
                  key: "pick",
                  title: "对比",
                  sort: false,
                  render: (r) => <input type="checkbox" checked={picked.includes(r.run_id)} onChange={() => toggle(r.run_id)} disabled={!r.summary} aria-label="勾选去对比" />,
                },
                { key: "name", title: "名字", render: (r) => <Link to={`/backtests/${r.run_id}`}>{r.name}</Link> },
                { key: "params", title: "参数", render: (r) => <code>{params(r.params)}</code>, sort: false },
                { key: "start", title: "起止", render: (r) => <span className="num">{r.start ?? "—"} → {r.end ?? "—"}</span> },
                { key: "status", title: "状态", render: (r) => <RunStatus status={r.status} /> },
                { key: "main", title: "主指标", num: true, render: (r) => signed(r.summary?.main), sort: (r) => r.summary?.main },
                { key: "main_t", title: "t", num: true, render: (r) => num(r.summary?.main_t), sort: (r) => r.summary?.main_t },
                { key: "passed", title: "过线", render: (r) => (r.summary ? <Pass ok={r.summary.passed} /> : "—"), sort: (r) => r.summary?.passed },
                { key: "s_d", title: "S 减 D", num: true, render: (r) => signed(r.summary?.s_d), sort: (r) => r.summary?.s_d },
                { key: "changed", title: "换档 %", num: true, render: (r) => num(r.summary?.changed, 1), sort: (r) => r.summary?.changed },
                { key: "dur", title: "用时", render: (r) => duration(r.started_at, r.finished_at), sort: false, className: "nowrap" },
                { key: "started_at", title: "开始（美东）", render: (r) => <span className="num">{time(r.started_at)}</span> },
              ]}
              foot={d.next_before && <Link to={`/backtests${qs({ name, status, before: d.next_before })}`}>更早的 →</Link>}
            />
          </div>
        )}
      </Load>
    </>
  );
}
