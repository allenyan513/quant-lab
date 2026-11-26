/** Backtest list: filter by name and status, tick several to compare. */
import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Backtests as B } from "../api/types";
import { Button, DataTable, fieldStyle, InlineField, Load, Pass, RunStatus, Tools } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Chip, Empty, Panel } from "../design/ui";
import { duration, num, signed, time } from "../lib/format";
import { useBase, useProductKey } from "../lib/product";

type Row = B["backtests"][number];

export function params(p: Record<string, unknown>): string {
  const s = Object.entries(p).map(([k, v]) => `${k}=${v}`).join(" ");
  return s || "(defaults)";
}

const tone = (v: number | null | undefined) => (v == null ? undefined : v > 0 ? "var(--up)" : v < 0 ? "var(--down)" : undefined);

export default function Backtests() {
  const base = useBase();
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const name = sp.get("name") ?? "";
  const status = sp.get("status") ?? "";
  // only backtests of this strategy's algorithms: filtered in the backend (the algorithms of the strategy in the registry) so paging lines up
  const q = useApi<B>(`/backtests${qs({ name, status, before: sp.get("before"), product: useProductKey() })}`, { refresh: 15 });
  const [picked, setPicked] = useState<string[]>([]);
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  return (
    <>
      <PageHead
        title="Backtests"
        lede="Backtests that have run and their conclusions; pick a few to compare side by side. To start one, run ql backtest <algorithm> --start … --end … on your machine; it shows up here when done."
        action={
          <span className="cx-inline">
            <Button disabled={picked.length < 2} onClick={() => nav(`${base}/backtests/compare?ids=${picked.join(",")}`)}>
              Compare selected{picked.length ? ` (${picked.length})` : ""}
            </Button>
            <Button onClick={() => nav(`${base}/algorithms`)}>Algorithm files</Button>
          </span>
        }
      />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <Tools>
            <InlineField label="Name">
              <select value={name} onChange={(e) => nav(`${base}/backtests${qs({ name: e.target.value, status })}`)} style={fieldStyle}>
                <option value="">All</option>
                {(q.data?.names ?? []).map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </select>
            </InlineField>
            <InlineField label="Status">
              <select value={status} onChange={(e) => nav(`${base}/backtests${qs({ name, status: e.target.value })}`)} style={fieldStyle}>
                {["", "queued", "running", "completed", "failed"].map((s) => (
                  <option key={s} value={s}>
                    {s || "All"}
                  </option>
                ))}
              </select>
            </InlineField>
          </Tools>
          <Load q={q} what="backtests">
            {(d) =>
              !d.backtests.length && !name && !status ? (
                <Panel flush>
                  <Empty>
                    No backtests yet. Run <code className="num">ql backtest &lt;algorithm&gt; --start … --end …</code> on your machine; it shows up here when done.
                  </Empty>
                </Panel>
              ) : (
              <DataTable<Row>
                rows={d.backtests}
                rowKey={(r) => r.run_id}
                fit
                empty="No backtests match these filters."
                cols={[
                  {
                    width: 64, key: "pick",
                    title: "Compare",
                    sort: false,
                    render: (r) =>
                      r.summary ? (
                        <Chip pressed={picked.includes(r.run_id)} onClick={() => toggle(r.run_id)}>
                          {picked.includes(r.run_id) ? "Selected" : "Select"}
                        </Chip>
                      ) : null,
                  },
                  { width: 140, key: "name", title: "Name", render: (r) => <Link to={`${base}/backtests/${r.run_id}`} className="c-accent-ink">{r.name}</Link> },
                  { width: 140, key: "params", title: "Parameters", render: (r) => <span className="num">{params(r.params)}</span>, sort: false },
                  { width: 220, key: "start", title: "Period", render: (r) => <span className="num">{r.start ?? "—"} → {r.end ?? "—"}</span> },
                  { width: 90, key: "status", title: "Status", render: (r) => <RunStatus status={r.status} /> },
                  { width: 80, key: "main", title: "Main metric", num: true, render: (r) => <span style={{ color: tone(r.summary?.main) }}>{signed(r.summary?.main)}</span>, sort: (r) => r.summary?.main },
                  { width: 64, key: "main_t", title: "t", num: true, render: (r) => num(r.summary?.main_t), sort: (r) => r.summary?.main_t },
                  { width: 72, key: "passed", title: "Passed", render: (r) => (r.summary ? <Pass ok={r.summary.passed} /> : "—"), sort: (r) => r.summary?.passed },
                  { width: 80, key: "s_d", title: "S minus D", num: true, render: (r) => signed(r.summary?.s_d), sort: (r) => r.summary?.s_d },
                  { width: 80, key: "changed", title: "Grade change %", num: true, render: (r) => num(r.summary?.changed, 1), sort: (r) => r.summary?.changed },
                  { width: 100, key: "dur", title: "Elapsed", num: true, render: (r) => duration(r.started_at, r.finished_at), sort: false },
                  { width: 150, key: "started_at", title: "Started (ET)", render: (r) => <span className="num">{time(r.started_at)}</span> },
                ]}
                foot={d.next_before && <Link to={`${base}/backtests${qs({ name, status, before: d.next_before })}`} className="c-accent-ink">Older →</Link>}
              />
              )
            }
          </Load>
        </div>
      </PageSection>
    </>
  );
}
