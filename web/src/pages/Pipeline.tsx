/** System > Pipeline (2026-12-03; canvas https://claude.ai/artifact/69B8B8rep2pwbxLo1LN6xq): what Cloud Scheduler calls and when,
 * what each call did, and the record of every step. Two tabs:
 *   Tonight  /pipeline[?night=YYYY-MM-DD]   the scheduled jobs, one night's calls on a timeline, that night's five steps, the watchdog
 *   Records  /pipeline/records               every run record (Runs.tsx; was Daily runs at /daily)
 * One request, GET /api/pipeline (quantlab/api/internal/pipeline.py). Times are US Eastern: the API sends them with the New York offset. */
import { useState } from "react";
import { Link, useLocation, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Pipeline as P, PipelineJob, PipelineStep, TaskCall, Tick } from "../api/types";
import { Button, Load } from "../components/console";
import { PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { Panel, PanelHead, Pill, type PillTone, Td, Th } from "../design/ui";
import { int } from "../lib/format";
import { stepName } from "../lib/status";
import RunRecords, { RECORDS } from "./Runs";

const AXIS = { from: 16 * 60, to: 23 * 60 };            // 16:00 (the close) to 23:00
const HOURS = [16, 17, 18, 19, 20, 21, 22, 23];
const MANUAL_CMD = "QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start daily --as-of DAY";

/** What a state is called on this page. */
const STATE_TEXT: Record<string, string> = {
  ran: "Started a run",
  running: "Running",
  busy: "Busy",
  nothing: "Nothing left",
  waiting: "Waiting for data",
  failed: "Failed",
  ok: "OK",
  problems: "Problems",
  upcoming: "Upcoming",
  missed: "No call received",
  unrecorded: "Not recorded",
};
const STATE_TONE: Record<string, PillTone> = { ran: "accent", running: "accent", failed: "down", ok: "up", problems: "warn", missed: "warn" };
const LEGEND: [string, string][] = [
  ["ran", "Started a run"],
  ["busy", "Busy (a run in progress)"],
  ["nothing", "Nothing left"],
  ["failed", "Failed"],
  ["ok", "Check OK"],
  ["problems", "Check found problems"],
  ["upcoming", "Upcoming"],
  ["missed", "No call received"],
];

// -- time helpers: the API's timestamps carry New York's offset, so the wall-clock parts are read from the string --
const hm = (iso: string | null | undefined) => (iso ? iso.slice(11, 16) : "—");
const dayOf = (iso: string) => iso.slice(0, 10);
const WEEKDAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
function weekday(d: string) {
  const [y, m, dd] = d.split("-").map(Number);
  return WEEKDAY[new Date(Date.UTC(y, m - 1, dd)).getUTCDay()];
}
const short = (d: string) => `${weekday(d)} ${d.slice(5)}`;
/** Minutes after midnight of the night's date (a call after midnight counts past 24:00). */
function minutes(iso: string, night: string) {
  const days = Math.round((Date.parse(dayOf(iso)) - Date.parse(night)) / 86400000);
  return days * 1440 + Number(iso.slice(11, 13)) * 60 + Number(iso.slice(14, 16));
}
const pos = (iso: string, night: string) => Math.max(0, Math.min(100, ((minutes(iso, night) - AXIS.from) / (AXIS.to - AXIS.from)) * 100));
function span(from: string | null, to: string | null) {
  if (!from) return "—";
  return to && hm(to) !== hm(from) ? `${hm(from)}–${hm(to)}` : hm(from);
}
function mins(from: string, to: string | null, now: string) {
  const s = (Date.parse(to ?? now) - Date.parse(from)) / 1000;
  return s < 60 ? `${Math.round(s)}s` : s < 3600 ? `${Math.round(s / 60)}m` : `${Math.floor(s / 3600)}h ${Math.round((s % 3600) / 60)}m`;
}
function until(iso: string, now: string) {
  const m = Math.max(0, Math.round((Date.parse(iso) - Date.parse(now)) / 60000));
  return m < 60 ? `in ${m} min` : `in ${Math.floor(m / 60)} h ${m % 60} min`;
}

export default function Pipeline() {
  const { pathname } = useLocation();
  const [params] = useSearchParams();
  const records = pathname.startsWith(RECORDS);
  const night = params.get("night");
  const q = useApi<P>(`/pipeline${qs({ night: records ? undefined : night ?? undefined })}`, { refresh: 60 });
  const d = q.data;
  return (
    <>
      <PageHead
        title="Pipeline"
        lede="The nightly pipeline: what Cloud Scheduler calls and when, what each call did, and the record of every step. Times are US Eastern."
        action={
          d && (
            <span className="ui-meta">
              Schedule from <span className="num">quantlab/jobs/schedule.py</span> · now{" "}
              <span className="num">
                {weekday(dayOf(d.now))} {dayOf(d.now)} {hm(d.now)}
              </span>
            </span>
          )
        }
      />
      <PageSection pad="flush">
        <TabStrip
          items={[
            { key: "tonight", href: "/pipeline", label: "Tonight", on: !records },
            {
              key: "records",
              href: RECORDS,
              on: records,
              label: (
                <>
                  Records{d ? <span className="num tab-count">{int(d.records)}</span> : null}
                </>
              ),
            },
          ]}
        />
      </PageSection>
      <PageSection pad="bottom">
        {records ? (
          <RunRecords />
        ) : (
          <Load q={q} what="the pipeline">
            {(p) => <Tonight d={p} />}
          </Load>
        )}
      </PageSection>
    </>
  );
}

function Tonight({ d }: { d: P }) {
  return (
    <div className="cx-stack">
      <Jobs d={d} />
      <Night d={d} />
      <div className="cx-main-aside grid-main-aside">
        <Steps d={d} />
        <div className="cx-stack">
          <Watchdog d={d} />
          <Panel>
            <div className="cx-stack-sm">
              <span className="ui-meta">Not on a schedule</span>
              <b>Reruns and backfills (owner)</b>
              <span className="ui-meta">A past grading day, latest first. Shows on this timeline as a round mark: a manual call.</span>
              <code className="num cx-cmd">{MANUAL_CMD}</code>
              <span className="ui-meta">
                Pause or resume: Cloud Scheduler (<span className="num">scripts/scheduler.sh</span>).
              </span>
            </div>
          </Panel>
        </div>
      </div>
    </div>
  );
}

// -- the jobs table --

function lastText(c: TaskCall, d: P) {
  if (c.task === "watchdog" && c.state === "ok") return `OK · ${d.strategies.length} of ${d.strategies.length}`;
  if (c.state === "problems") return `${c.problems?.length ?? 0} problem(s)`;
  return STATE_TEXT[c.state] ?? c.state;
}

function Jobs({ d }: { d: P }) {
  return (
    <Panel flush>
      <PanelHead title="Scheduled jobs" note={`${d.jobs.length} jobs · weekdays only`} />
      <div className="cx-scroll">
        <table>
          <thead>
            <tr>
              <Th>Job</Th>
              <Th>When</Th>
              <Th>Calls</Th>
              <Th>Next</Th>
              <Th>Last call</Th>
              <Th>Last 10 nights</Th>
            </tr>
          </thead>
          <tbody>
            {d.jobs.map((j) => (
              <JobRow key={j.name} j={j} d={d} />
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function JobRow({ j, d }: { j: PipelineJob; d: P }) {
  const sameDay = dayOf(j.next) === dayOf(d.now);
  return (
    <tr>
      <Td>
        <div className="cx-stack-sm">
          <span className="num fw6">{j.name}</span>
          <span className="ui-meta">{j.about}</span>
        </div>
      </Td>
      <Td>
        <div className="cx-stack-sm">
          <span>{j.when}</span>
          <span className="num ui-meta">
            {j.cron} · {j.per_night} call{j.per_night === 1 ? "" : "s"} a night
          </span>
        </div>
      </Td>
      <Td className="num ui-nw">POST {j.path}</Td>
      <Td>
        <div className="cx-stack-sm">
          <span className="num">{sameDay ? hm(j.next) : `${weekday(dayOf(j.next))} ${hm(j.next)}`}</span>
          <span className="ui-meta">{until(j.next, d.now)}</span>
        </div>
      </Td>
      <Td>
        {j.last ? (
          <div className="cx-stack-sm">
            <span className="num">{dayOf(j.last.called_at) === dayOf(d.now) ? hm(j.last.called_at) : `${short(dayOf(j.last.called_at))} ${hm(j.last.called_at)}`}</span>
            <span>
              <Pill tone={STATE_TONE[j.last.state] ?? "muted"}>{lastText(j.last, d)}</Pill>
            </span>
          </div>
        ) : (
          <span className="ui-meta">None recorded</span>
        )}
      </Td>
      <Td>
        <div className="cx-inline" style={{ gap: 3, flexWrap: "nowrap" }}>
          {j.nights.map((n) => (
            <Link
              key={n.night}
              to={`/pipeline${qs({ night: n.night })}`}
              title={`${n.night}: ${NIGHT_TEXT[n.state] ?? n.state}`}
              aria-label={`${n.night}: ${NIGHT_TEXT[n.state] ?? n.state}`}
              className={`cx-sq cx-st-${n.state}`}
            />
          ))}
        </div>
      </Td>
    </tr>
  );
}

const NIGHT_TEXT: Record<string, string> = {
  ok: "done",
  problems: "the check found problems",
  failed: "never finished",
  missed: "no call received",
  running: "running",
  unrecorded: "before calls were recorded",
  upcoming: "not started yet",
};

// -- one night: switcher, timeline, legend, the picked call --

function Night({ d }: { d: P }) {
  const n = d.night;
  const ticks = d.ticks;
  const calls: { key: string; tick?: Tick; call: TaskCall | null; job: string; at: string; state: string; manual?: boolean }[] = [
    ...ticks.map((t, i) => ({ key: `t${i}`, tick: t, call: t.call, job: t.job, at: t.at, state: t.state })),
    ...d.others.map((c) => ({
      key: c.call_id,
      call: c,
      job: c.task === "watchdog" ? "quantlab-watchdog" : "quantlab-daily",
      at: c.called_at,
      state: c.state,
      manual: true,
    })),
  ];
  const first = calls.find((c) => c.state === "ran") ?? calls.find((c) => c.call) ?? calls[0];
  const [picked, setPicked] = useState<string | undefined>(undefined);
  const on = calls.find((c) => c.key === picked) ?? first;
  const missed = ticks.filter((t) => t.state === "missed");
  const worked = ticks.find((t) => t.state === "ran");
  const isTonight = n.day === d.tonight;
  const nowLeft = isTonight && minutes(d.now, n.day) <= AXIS.to + 60 ? pos(d.now, n.day) : null;
  const lanes = [
    { job: "quantlab-daily", task: "daily" },
    { job: "quantlab-watchdog", task: "watchdog" },
  ];
  const laneCalls = (task: string) => calls.filter((c) => (c.tick ? c.tick.task === task : c.call?.task === task));
  const laneNote = (task: string) => {
    const mine = ticks.filter((t) => t.task === task);
    const came = mine.filter((t) => t.call).length;
    const past = mine.filter((t) => t.state !== "upcoming").length;
    const problems = task === "watchdog" ? mine.find((t) => t.call?.problems?.length)?.call?.problems?.length : 0;
    const base = came === past ? `${came} call${came === 1 ? "" : "s"}` : `${came} of ${past} calls`;
    return problems ? `${base} · ${problems} problem${problems === 1 ? "" : "s"}` : base;
  };
  const hours = (
    <>
      {HOURS.map((h) => (
        <span key={h} aria-hidden className="cx-tl-hour" style={{ left: `${((h * 60 - AXIS.from) / (AXIS.to - AXIS.from)) * 100}%` }} />
      ))}
      {nowLeft !== null && <span aria-hidden className="cx-tl-now" style={{ left: `${nowLeft}%` }} />}
    </>
  );
  const tick = (c: (typeof calls)[number]) => (
    <button
      key={c.key}
      type="button"
      className={`cx-tick cx-st-${c.state}${c.manual ? " cx-tick-manual" : ""}`}
      style={{ left: `${pos(c.at, n.day)}%` }}
      aria-pressed={on?.key === c.key}
      title={`${hm(c.at)} ${c.job}${c.manual ? " (manual)" : ""}: ${(STATE_TEXT[c.state] ?? c.state).toLowerCase()}`}
      aria-label={`${hm(c.at)} ${c.job}${c.manual ? " (manual)" : ""}: ${(STATE_TEXT[c.state] ?? c.state).toLowerCase()}`}
      onClick={() => setPicked(c.key)}
    />
  );
  return (
    <Panel>
      <div className="cx-inline" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 12, marginBottom: 14 }}>
        <div className="cx-stack-sm">
          <h2 className="ui-ph-t" style={{ margin: 0 }}>
            The night of <span className="num">{n.day}</span>
          </h2>
          <span className="ui-meta">
            Grading day <span className="num">{n.grading_day}</span> · data through the <span className="num">{n.data_day}</span> close · click a
            call to see what it did
          </span>
        </div>
        <div className="cx-inline" style={{ gap: 8 }}>
          <Link className="cx-btn" to={`/pipeline${qs({ night: n.prev })}`}>
            ‹ {short(n.prev)}
          </Link>
          <Pill tone={isTonight ? "accent" : "muted"} size="md">
            {short(n.day)}
            {isTonight ? " · tonight" : ""}
          </Pill>
          {n.next ? (
            <Link className="cx-btn" to={`/pipeline${qs({ night: n.next === d.tonight ? undefined : n.next })}`}>
              {short(n.next)} ›
            </Link>
          ) : (
            <Button disabled>{short(nextWeekday(n.day))} ›</Button>
          )}
        </div>
      </div>

      {missed.length > 0 && (
        <div className="cx-warnbox">
          <Pill tone="warn">No call received</Pill>
          <span>
            Cloud Scheduler made no call at <span className="num">{missed.map((t) => hm(t.at)).join(", ")}</span>
            {worked ? (
              <>
                ; the <span className="num">{hm(worked.at)}</span> call did its work
              </>
            ) : null}
            . If a whole night shows no calls, the job is probably paused in Cloud Scheduler.
          </span>
        </div>
      )}

      <div className="cx-tl">
        <span />
        <div className="cx-tl-axis">
          {HOURS.map((h) => (
            <span
              key={h}
              className="num ui-meta"
              style={{
                left: `${((h * 60 - AXIS.from) / (AXIS.to - AXIS.from)) * 100}%`,
                transform: h === 23 ? "translateX(-100%)" : h === 16 ? "none" : "translateX(-50%)",
              }}
            >
              {h}:00
            </span>
          ))}
        </div>
        {lanes.map((l, i) => (
          <Lane
            key={l.job}
            label={
              <>
                <b className="num">{l.job}</b>
                <span className="ui-meta">{laneNote(l.task)}</span>
              </>
            }
            alt
            end={i === lanes.length - 1}
            after={i === 0 ? <RunsLane d={d} hours={hours} /> : null}
          >
            {hours}
            {i === 0 && <span aria-hidden className="cx-tl-close" />}
            {laneCalls(l.task).map(tick)}
            {i === lanes.length - 1 && nowLeft !== null && (
              <span className="num cx-tl-nowlabel" style={{ left: `${nowLeft}%` }}>
                now {hm(d.now)}
              </span>
            )}
          </Lane>
        ))}
      </div>

      <div className="cx-inline" style={{ gap: 16, flexWrap: "wrap", marginTop: 12 }}>
        {[...LEGEND, ...(ticks.some((t) => t.state === "unrecorded") ? [["unrecorded", "Not recorded (before calls were kept)"] as [string, string]] : [])].map(
          ([s, label]) => (
            <span key={s} className="cx-inline ui-meta" style={{ gap: 6 }}>
              <span aria-hidden className={`cx-sq cx-st-${s}`} style={{ width: 12, height: 12 }} />
              {label}
            </span>
          ),
        )}
        <span className="cx-inline ui-meta" style={{ gap: 6 }}>
          <span aria-hidden style={{ display: "inline-block", width: 2, height: 14, background: "var(--text)" }} />
          16:00 market close
        </span>
      </div>

      {on && <CallBox c={on} d={d} />}
    </Panel>
  );
}

function nextWeekday(day: string) {
  const t = new Date(`${day}T12:00:00Z`);
  do t.setUTCDate(t.getUTCDate() + 1);
  while (t.getUTCDay() === 0 || t.getUTCDay() === 6);
  return t.toISOString().slice(0, 10);
}

function Lane({ label, children, alt, end, after }: { label: React.ReactNode; children: React.ReactNode; alt?: boolean; end?: boolean; after?: React.ReactNode }) {
  return (
    <>
      <div className={`cx-tl-label${end ? " cx-tl-end" : ""}`}>{label}</div>
      <div className={`cx-tl-track${alt ? " cx-tl-alt" : ""}${end ? " cx-tl-end" : ""}`}>{children}</div>
      {after}
    </>
  );
}

/** "What ran": one bar per step that ran (data, features, result files, paper), and a short red mark for each failed try. */
const BAR: Record<string, string> = { data: "var(--accent)", features: "var(--series-2)", results: "var(--up)", paper: "var(--series-3)" };
const kindOf = (product: string) => (product === "data" || product === "features" ? product : product.startsWith("paper:") ? "paper" : "results");

function RunsLane({ d, hours }: { d: P; hours: React.ReactNode }) {
  const n = d.night.day;
  const ok = d.runs.filter((r) => r.status !== "failed");
  const failed = d.runs.filter((r) => r.status === "failed");
  const first = d.runs[0];
  const last = d.runs.map((r) => r.finished_at).filter(Boolean).sort().pop() ?? null;
  const parts = d.steps
    .filter((s) => ["data", "features", "results", "paper"].includes(s.key))
    .map((s) => `${s.key} ${s.span.from ? mins(s.span.from, s.span.to, d.now) : "—"}`);
  return (
    <Lane
      label={
        <>
          <b>What ran</b>
          <span className="ui-meta">
            {d.runs.length ? `${d.runs.length} run${d.runs.length === 1 ? "" : "s"}${failed.length ? `, ${failed.length} failed` : ""}` : "nothing yet"}
          </span>
        </>
      }
    >
      {hours}
      {ok.map((r) => {
        const left = pos(r.started_at, n);
        const right = pos(r.finished_at ?? d.now, n);
        return (
          <span
            key={r.run_id}
            className="cx-tl-bar"
            title={`${stepName(r.product)} ${hm(r.started_at)}–${hm(r.finished_at)}`}
            style={{ left: `${left}%`, width: `${Math.max(right - left, 0.3)}%`, background: BAR[kindOf(r.product)] }}
          />
        );
      })}
      {failed.map((r) => (
        <span
          key={r.run_id}
          className="cx-tl-retry"
          title={`${hm(r.started_at)} ${stepName(r.product)}: ${r.error_kind ?? "failed"}${r.error ? ` — ${r.error}` : ""}`}
          style={{ left: `${pos(r.started_at, n)}%` }}
        />
      ))}
      {first && (
        <span className="num ui-meta cx-tl-note" style={{ left: `${Math.min(pos(first.started_at, n), 60)}%` }}>
          {span(first.started_at, last)} · {parts.join(" · ")}
        </span>
      )}
    </Lane>
  );
}

/** The picked call: when, from whom, what it answered, what it did. */
function CallBox({ c, d }: { c: { call: TaskCall | null; job: string; at: string; state: string; manual?: boolean }; d: P }) {
  const call = c.call;
  const from = call ? (call.source === "scheduler" ? "Cloud Scheduler" : "Manual (ql admin job start)") : "Cloud Scheduler (expected)";
  const ua = call
    ? call.source === "scheduler"
      ? "User-Agent: Google-Cloud-Scheduler"
      : "the owner's token, any other User-Agent"
    : c.state === "upcoming"
      ? "not called yet"
      : c.state === "unrecorded"
        ? "calls were not recorded yet that night"
        : "no call received";
  const answer = call ? `${call.http_status ?? "—"} · ${(STATE_TEXT[c.state] ?? c.state).toLowerCase()}` : STATE_TEXT[c.state] ?? c.state;
  let took = "";
  if (call?.http_status === 202) took = call.finished_at ? `answered at once; the run went on to ${hm(call.finished_at)}` : "answered at once; the run is going on";
  else if (call?.seconds != null) took = `answered in ${call.seconds} s`;
  return (
    <div className="cx-call">
      <div className="cx-stack-sm">
        <span className="ui-meta">Call</span>
        <span className="num fw6 cx-call-time">{hm(call?.called_at ?? c.at)}</span>
        <span className="num ui-meta">{c.job}</span>
      </div>
      <div className="cx-stack-sm">
        <span className="ui-meta">From</span>
        <span>{from}</span>
        <span className="ui-meta">{ua}</span>
      </div>
      <div className="cx-stack-sm">
        <span className="ui-meta">Answer</span>
        <span>
          <Pill tone={STATE_TONE[c.state] ?? "muted"}>{answer}</Pill>
        </span>
        {took && <span className="ui-meta">{took}</span>}
      </div>
      <div className="cx-stack-sm">
        <span className="ui-meta">What it did</span>
        {did(c, d).map((line, i) => (
          <span key={i} style={{ fontSize: 13 }}>
            {line}
          </span>
        ))}
        {call?.task === "daily" && (
          <Link className="c-accent-ink" style={{ fontSize: 13 }} to={`${RECORDS}${qs({ from: d.night.day, to: d.night.grading_day })}`}>
            Records for this night →
          </Link>
        )}
      </div>
    </div>
  );
}

function did(c: { call: TaskCall | null; state: string }, d: P): string[] {
  const call = c.call;
  if (!call) {
    if (c.state === "upcoming") return ["Will find nothing left unless something fails before then"];
    if (c.state === "unrecorded") return ["Calls are recorded from 2026-12-03 on; see Records for the runs"];
    return ["Nothing: the call never came. Paused in Cloud Scheduler, or it could not reach the service"];
  }
  if (call.task === "watchdog") {
    if (call.state === "ok") return [`${d.strategies.join(" and ") || "No strategy"} have their ${d.night.grading_day} files`, "No migrations waiting; no email sent"];
    if (call.problems?.length) return [...call.problems, "Each problem emailed Allen"];
    return [call.error ?? "The check did not finish"];
  }
  if (c.state === "busy") return ["Nothing: another run held the pipeline lock"];
  if (c.state === "running") return ["Running now"];
  const worked = call.steps.filter((s) => s.state !== "skipped");
  if (!worked.length && c.state !== "failed") return [`Nothing: every step for ${d.night.grading_day} was done`];
  const lines = worked.map((s) => `${stepName(s.name.split(":")[0])}${s.name.includes(":") ? ` ${s.name.split(":")[1]}` : ""}: ${s.state}${s.seconds >= 60 ? ` (${Math.round(s.seconds / 60)}m)` : ""}`);
  if (call.error) lines.push(call.error);
  const bad = worked.find((s) => s.state === "failed");
  if (bad?.detail) lines.push(bad.detail);
  return lines.length ? lines : ["Failed before any step ran"];
}

// -- the night's five steps and the watchdog --

const STEP: Record<string, { n: number; title: string; about: (d: P) => React.ReactNode }> = {
  data: {
    n: 1,
    title: "Data update",
    about: (d) => (
      <>
        Prices, market caps, statements through the <span className="num">{d.night.data_day}</span> close
      </>
    ),
  },
  checks: { n: 2, title: "Checks", about: () => "The new data version is released" },
  features: {
    n: 3,
    title: "Features and coverage",
    about: (d) => (
      <>
        The features table for <span className="num">{d.night.grading_day}</span>
      </>
    ),
  },
  results: { n: 4, title: "Result files", about: () => null },
  paper: { n: 5, title: "Paper trading", about: () => null },
};

function stepPill(s: PipelineStep): { tone: PillTone; text: string } {
  if (s.key === "paper" && s.of === 0) return { tone: "muted", text: "None on" };
  if (s.key === "results" || s.key === "paper") {
    const tone: PillTone = s.status === "succeeded" ? "up" : s.status === "failed" ? "down" : s.status === "running" ? "accent" : "muted";
    return { tone, text: `${s.done} of ${s.of}` };
  }
  const tries = s.attempts > 1 ? ` · ${s.attempts} tries` : "";
  switch (s.status) {
    case "succeeded":
      return { tone: "up", text: `Succeeded${tries}` };
    case "passed":
      return { tone: "up", text: "Passed" };
    case "failed":
      return { tone: "down", text: `Failed${tries}` };
    case "running":
      return { tone: "accent", text: "Running" };
    case "waiting":
      return { tone: "warn", text: "Waiting for FMP" };
    default:
      return { tone: "muted", text: "Not run" };
  }
}

function Items({ s }: { s: PipelineStep }) {
  if (s.key === "paper" && s.of === 0)
    return (
      <>
        No strategy has <span className="num">paper_trade</span> on
      </>
    );
  return (
    <>
      {s.items.map((it, i) => (
        <span key={it.id}>
          {i > 0 && " · "}
          <span className="num">{it.id}</span>{" "}
          {it.status === "succeeded" ? hm(it.finished_at) : it.status === "failed" ? <span style={{ color: "var(--down-ink)" }}>failed{it.error ? `: ${it.error}` : ""}</span> : it.status === "none" ? "not yet" : it.status}
        </span>
      ))}
    </>
  );
}

function Steps({ d }: { d: P }) {
  const isTonight = d.night.day === d.tonight;
  return (
    <Panel flush>
      <PanelHead title={isTonight ? "Tonight's pipeline" : "That night's pipeline"}>
        <Link to={RECORDS} className="ui-meta c-accent-ink">
          All records →
        </Link>
      </PanelHead>
      <div className="cx-scroll">
        <table>
          <tbody>
            {d.steps.map((s) => {
              const st = STEP[s.key];
              const pill = stepPill(s);
              return (
                <tr key={s.key}>
                  <Td className="num ui-meta" style={{ width: 28 }}>
                    {st?.n}
                  </Td>
                  <Td>
                    <div className="cx-stack-sm">
                      <b>{st?.title ?? s.key}</b>
                      <span className="ui-meta">{s.key === "results" || s.key === "paper" ? <Items s={s} /> : st?.about(d)}</span>
                      {s.error && s.key !== "results" && s.key !== "paper" && (
                        <span className="ui-meta cx-wrap" style={{ color: "var(--down-ink)" }}>{s.error}</span>
                      )}
                    </div>
                  </Td>
                  <Td className="num ui-meta ui-nw">{span(s.span.from, s.span.to)}</Td>
                  <Td className="ta-right ui-nw">
                    <Pill tone={pill.tone}>{pill.text}</Pill>
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}

function Watchdog({ d }: { d: P }) {
  const w = d.watchdog;
  const files = (
    <>
      Result files for <span className="num">{d.night.grading_day}</span>:{" "}
      {d.strategies.map((s, i) => (
        <span key={s}>
          {i > 0 && ", "}
          <span className="num">{s}</span>
        </span>
      ))}
      .
    </>
  );
  return (
    <Panel>
      <div className="cx-stack-sm">
        {!w ? (
          <>
            <span className="ui-meta">Watchdog · checks at 21:30</span>
            <b>Not checked yet this night</b>
            <span className="ui-meta">{files} If one is missing at 21:30 it emails Allen.</span>
          </>
        ) : w.state === "ok" ? (
          <>
            <span className="ui-meta">
              Watchdog · last check <span className="num">{hm(w.called_at)}</span>
            </span>
            <span className="cx-inline" style={{ gap: 8 }}>
              <Pill tone="up" size="md">
                OK
              </Pill>
              <b>Every live strategy has its file</b>
            </span>
            <span className="ui-meta">{files} No migrations waiting. If one is missing at 21:30 it emails Allen.</span>
          </>
        ) : (
          <>
            <span className="ui-meta">
              Watchdog · check at <span className="num">{hm(w.called_at)}</span>
            </span>
            <span className="cx-inline" style={{ gap: 8 }}>
              <Pill tone={w.state === "problems" ? "warn" : "down"} size="md">
                {w.state === "problems" ? `${w.problems?.length} problem${w.problems?.length === 1 ? "" : "s"}` : "Failed"}
              </Pill>
              <b>{w.state === "problems" ? "Something is missing" : "The check did not finish"}</b>
            </span>
            {(w.problems ?? []).map((p, i) => (
              <span key={i} className="ui-meta">
                {p}
              </span>
            ))}
            {w.error && <span className="ui-meta" style={{ color: "var(--down-ink)" }}>{w.error}</span>}
            {w.state === "problems" && (
              <span className="ui-meta">
                Email “quant-lab: pipeline alert” sent to Allen at <span className="num">{hm(w.called_at)}</span>.
              </span>
            )}
          </>
        )}
      </div>
    </Panel>
  );
}
