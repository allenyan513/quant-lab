/** 回测列表：可按名字、状态筛选，勾几个去对比。 */
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Backtests as B } from "../api/types";
import { Button, DataTable, fieldStyle, InlineField, Load, Pass, RunStatus, Tools } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Chip, Empty, Panel } from "../design/ui";
import { duration, num, signed, time } from "../lib/format";
import { useBase, useProductInfo } from "../lib/product";

type Row = B["backtests"][number];

export function params(p: Record<string, unknown>): string {
  const s = Object.entries(p).map(([k, v]) => `${k}=${v}`).join(" ");
  return s || "（默认）";
}

const tone = (v: number | null | undefined) => (v == null ? undefined : v > 0 ? "var(--up)" : v < 0 ? "var(--down)" : undefined);

export default function Backtests() {
  const base = useBase();
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const name = sp.get("name") ?? "";
  const status = sp.get("status") ?? "";
  const raw = useApi<B>(`/backtests${qs({ name, status, before: sp.get("before") })}`, { refresh: 15 });
  const mine = useProductInfo()?.algorithms; // 这个策略的算法；回测按算法的名字归到策略下面
  const q = { ...raw, data: raw.data && mine ? { ...raw.data, backtests: raw.data.backtests.filter((r) => mine.includes(r.name)), names: raw.data.names.filter((n) => mine.includes(n)) } : raw.data };
  const [picked, setPicked] = useState<string[]>([]);
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  return (
    <>
      <PageHead
        title="回测"
        lede="跑过的回测和它们的结论；选几个可以并排比"
        action={
          <span className="cx-inline">
            <Button disabled={picked.length < 2} onClick={() => nav(`${base}/backtests/compare?ids=${picked.join(",")}`)}>
              对比勾选的{picked.length ? ` ${picked.length} 个` : ""}
            </Button>
            <Button onClick={() => nav(`${base}/algorithms`)}>算法文件</Button>
            <Button kind="primary" onClick={() => nav(`${base}/backtests/new`)}>
              新建回测
            </Button>
          </span>
        }
      />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <Tools>
            <InlineField label="名字">
              <select value={name} onChange={(e) => nav(`${base}/backtests${qs({ name: e.target.value, status })}`)} style={fieldStyle}>
                <option value="">全部</option>
                {(q.data?.names ?? []).map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </InlineField>
            <InlineField label="状态">
              <select value={status} onChange={(e) => nav(`${base}/backtests${qs({ name, status: e.target.value })}`)} style={fieldStyle}>
                {["", "queued", "running", "completed", "failed"].map((s) => (
                  <option key={s} value={s}>
                    {s || "全部"}
                  </option>
                ))}
              </select>
            </InlineField>
          </Tools>
          <Load q={q} what="回测">
            {(d) =>
              !d.backtests.length && !name && !status ? (
                <Panel flush>
                  <Empty>
                    还没有回测。
                    <span className="cx-inline" style={{ justifyContent: "center", marginTop: 12 }}>
                      <Button kind="primary" onClick={() => nav(`${base}/backtests/new`)}>
                        新建回测
                      </Button>
                    </span>
                  </Empty>
                </Panel>
              ) : (
              <DataTable<Row>
                rows={d.backtests}
                rowKey={(r) => r.run_id}
                fit
                empty={
                  <>
                    还没有回测。<Link to={`${base}/backtests/new`} className="c-accent-ink">新建一个</Link>
                  </>
                }
                cols={[
                  {
                    width: 64, key: "pick",
                    title: "对比",
                    sort: false,
                    render: (r) =>
                      r.summary ? (
                        <Chip pressed={picked.includes(r.run_id)} onClick={() => toggle(r.run_id)}>
                          {picked.includes(r.run_id) ? "已选" : "选"}
                        </Chip>
                      ) : null,
                  },
                  { width: 140, key: "name", title: "名字", render: (r) => <Link to={`${base}/backtests/${r.run_id}`} className="c-accent-ink">{r.name}</Link> },
                  { width: 140, key: "params", title: "参数", render: (r) => <span className="num">{params(r.params)}</span>, sort: false },
                  { width: 220, key: "start", title: "起止", render: (r) => <span className="num">{r.start ?? "—"} → {r.end ?? "—"}</span> },
                  { width: 90, key: "status", title: "状态", render: (r) => <RunStatus status={r.status} /> },
                  { width: 80, key: "main", title: "主指标", num: true, render: (r) => <span style={{ color: tone(r.summary?.main) }}>{signed(r.summary?.main)}</span>, sort: (r) => r.summary?.main },
                  { width: 64, key: "main_t", title: "t", num: true, render: (r) => num(r.summary?.main_t), sort: (r) => r.summary?.main_t },
                  { width: 72, key: "passed", title: "过线", render: (r) => (r.summary ? <Pass ok={r.summary.passed} /> : "—"), sort: (r) => r.summary?.passed },
                  { width: 80, key: "s_d", title: "S 减 D", num: true, render: (r) => signed(r.summary?.s_d), sort: (r) => r.summary?.s_d },
                  { width: 80, key: "changed", title: "换档 %", num: true, render: (r) => num(r.summary?.changed, 1), sort: (r) => r.summary?.changed },
                  { width: 100, key: "dur", title: "用时", num: true, render: (r) => duration(r.started_at, r.finished_at), sort: false },
                  { width: 150, key: "started_at", title: "开始（美东）", render: (r) => <span className="num">{time(r.started_at)}</span> },
                ]}
                foot={d.next_before && <Link to={`${base}/backtests${qs({ name, status, before: d.next_before })}`} className="c-accent-ink">更早的 →</Link>}
              />
              )
            }
          </Load>
        </div>
      </PageSection>
    </>
  );
}
