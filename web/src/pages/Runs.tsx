/** System > Pipeline > Records (was Daily runs, /daily): every run record, filterable. Cloud Scheduler starts the pipeline
 * (quantlab/jobs/schedule.py); reruns and backfills are started by the owner with ql admin job start. */
import { Fragment, type ReactElement, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Run, Runs as R } from "../api/types";
import { Button, fieldStyle, InlineField, Load, RunStatus, textStyle, Tools } from "../components/console";
import { Chip, Empty, Panel, Td, Th } from "../design/ui";
import { duration, time } from "../lib/format";
import { runState, stepName } from "../lib/status";

const STATUSES = ["", "running", "succeeded", "failed"];

export const RECORDS = "/pipeline/records";

/** The Records tab: filters on top, the runs grouped by day below. Its page head and tabs are Pipeline's. */
export default function RunRecords() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const f = Object.fromEntries(params.entries());
  const here = RECORDS;
  const q = useApi<R>(`/runs${qs({ status: f.status, model: f.model, from: f.from, to: f.to, before: f.before, limit: 100 })}`, { refresh: 30 });
  const models = q.data?.models ?? [];
  const set = (k: string, v: string) => {
    const next = { ...f, [k]: v };
    delete next.before;
    nav(`${here}${qs(next)}`);
  };
  return (
        <div className="cx-stack">
          <Tools>
            <InlineField label="Status">
              <select value={f.status ?? ""} onChange={(e) => set("status", e.target.value)} style={textStyle}>
                {STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {s ? runState(s).text : "All"}
                  </option>
                ))}
              </select>
            </InlineField>
            {models.length > 0 && (
              <InlineField label="Version">
                <select value={f.model ?? ""} onChange={(e) => set("model", e.target.value)} style={fieldStyle}>
                  <option value="">All</option>
                  {models.map((m) => (
                    <option key={m}>{m}</option>
                  ))}
                </select>
              </InlineField>
            )}
            <InlineField label="From">
              <input type="date" value={f.from ?? ""} onChange={(e) => set("from", e.target.value)} style={fieldStyle} />
            </InlineField>
            <InlineField label="To">
              <input type="date" value={f.to ?? ""} onChange={(e) => set("to", e.target.value)} style={fieldStyle} />
            </InlineField>
            {Object.keys(f).length > 0 && <Chip onClick={() => nav(here)}>Clear filters</Chip>}
            <span className="ui-meta" style={{ marginLeft: "auto" }}>
              Rerun or backfill (owner): <code className="num">QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start daily --as-of DAY</code>
            </span>
          </Tools>
          <Load q={q} what="runs">
            {(d) => <Grouped runs={d.runs} more={d.next_before ? `${here}${qs({ ...f, before: d.next_before })}` : null} />}
          </Load>
        </div>
  );
}

/** Consecutive failures of the same step with the same error, newest first. A streak of 4 or more keeps its newest two and its
 * oldest one and folds the rest into one row ("Attempts 2–7: same error · show 6 more"). */
const isRun = (x: Run | ReactElement): x is Run => "run_id" in x;

export type Folded = { kind: "run"; run: Run } | { kind: "fold"; key: string; runs: Run[] };
export function fold(runs: Run[]): Folded[] {
  const out: Folded[] = [];
  const same = (a: Run, b: Run) =>
    a.status === "failed" && b.status === "failed" && a.product === b.product && a.model_version === b.model_version && a.error === b.error;
  for (let i = 0; i < runs.length; ) {
    let j = i + 1;
    while (j < runs.length && same(runs[i], runs[j])) j++;
    const streak = runs.slice(i, j);
    if (streak.length >= 4) {
      out.push({ kind: "run", run: streak[0] }, { kind: "run", run: streak[1] });
      out.push({ kind: "fold", key: streak[2].run_id, runs: streak.slice(2, -1) });
      out.push({ kind: "run", run: streak[streak.length - 1] });
    } else streak.forEach((run) => out.push({ kind: "run", run }));
    i = j;
  }
  return out;
}

/** Grouped by day: each group has a date row ("2026-11-20 · 5 runs · all succeeded"), with that day's runs below. */
function Grouped({ runs, more }: { runs: Run[]; more: string | null }) {
  const nav = useNavigate();
  const [open, setOpen] = useState<Set<string>>(new Set());
  if (!runs.length)
    return (
      <Panel flush>
        <Empty>No runs match these filters.</Empty>
      </Panel>
    );
  const days = [...new Set(runs.map((r) => r.as_of))];
  // the failure reason does not take a column: an extra row appears only under a failed run
  const failed = (r: Run) => r.status === "failed" && !!r.error;
  const cols = 7;
  const summary = (rs: Run[]) => {
    const ok = rs.filter((r) => r.status === "succeeded").length;
    const bad = rs.filter((r) => r.status === "failed").length;
    if (ok === rs.length) return "All succeeded";
    return [ok && `${ok} succeeded`, bad && `${bad} failed`, rs.length - ok - bad && `${rs.length - ok - bad} other`].filter(Boolean).join(" · ");
  };
  return (
    <Panel flush>
      <div className="cx-scroll">
        <table>
          <thead>
            <tr>
              <Th width={80}>Started</Th>
              <Th width={150}>Step · version</Th>
              <Th width={180}>Status</Th>
              <Th align="right" width={110}>
                Elapsed
              </Th>
              <Th width={130}>Code</Th>
              <Th width={110}>Data version</Th>
              <Th className="cx-fill" />
            </tr>
          </thead>
          <tbody>
            {days.map((day) => {
              const rs = runs.filter((r) => r.as_of === day);
              return (
                <Fragment key={day}>
                  <tr className="cx-group">
                    <Td colSpan={cols}>
                      <span className="num c-text">{day}</span> · {rs.length} run(s) · {summary(rs)}
                    </Td>
                  </tr>
                  {fold(rs).flatMap((x): (Run | ReactElement)[] => {
                    if (x.kind === "run") return [x.run];
                    if (open.has(x.key)) return x.runs;
                    const attempts = x.runs.map((r) => r.attempt);
                    return [
                      <tr key={x.key}>
                        <Td />
                        <Td colSpan={cols - 1}>
                          <Button onClick={() => setOpen(new Set(open).add(x.key))}>
                            Attempts {Math.min(...attempts)}–{Math.max(...attempts)}: same error · show {x.runs.length} more
                          </Button>
                        </Td>
                      </tr>,
                    ];
                  }).map((r) => !isRun(r) ? r : (
                    <Fragment key={r.run_id}>
                    <tr className="cx-click" onClick={() => nav(`${RECORDS}/${r.run_id}`)}>
                      <Td className="num">{time(r.started_at, false)}</Td>
                      <Td className="ui-nw">
                        <span className="num">{stepName(r.product)}</span>
                        {r.model_version !== "-" && <span className="c-muted"> · {r.model_version}</span>}
                      </Td>
                      <Td className="ui-nw">
                        <RunStatus status={r.status} errorKind={r.error_kind} />
                        {r.attempt > 1 && <span className="ui-meta"> attempt {r.attempt}</span>}
                      </Td>
                      <Td num>{duration(r.started_at, r.finished_at)}</Td>
                      <Td className="num cx-nowrap">{r.code_version ?? "—"}</Td>
                      <Td className="num" color="var(--muted)">
                        <span title={r.data_version ?? undefined}>{r.data_version ? `…${r.data_version.slice(-6)}` : "—"}</span>
                      </Td>
                      <Td className="cx-fill" />
                    </tr>
                    {failed(r) && (
                      <tr className="cx-click" onClick={() => nav(`${RECORDS}/${r.run_id}`)}>
                        <Td />
                        <Td colSpan={cols - 1} className="cx-wrap" color="var(--down-ink)">
                          {r.error}
                        </Td>
                      </tr>
                    )}
                    </Fragment>
                  ))}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      {more && (
        <div className="cx-foot">
          <Link to={more} className="c-accent-ink">
            Earlier →
          </Link>
        </div>
      )}
    </Panel>
  );
}
