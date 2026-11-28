/** Review: three queues of suspicious market caps, suspicious prices and unmatched splits (judge "real" or "wrong", a run of consecutive days is judged together);
 * judged ones can be looked up and changed; the queue of data issues (new securities, inferred ticker changes, pending splits, missing FX rates...) is marked handled or ignored.
 * An unmatched split blocks the whole data update: once judged (real or not) the next update lets it through; the data itself is not changed. */
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { post } from "../api/client";
import { useApi } from "../api/hooks";
import type { Issue, Issues, ReviewKind, Reviews, Suspect, Suspects, Window } from "../api/types";
import { Lines } from "../charts";
import { ConfirmDialog, DataTable, Load, textStyle, Tools, useToast } from "../components/console";
import { PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Chip, Pill, Segmented } from "../design/ui";
import { money, num, time } from "../lib/format";
import { issueDetail, issueKind } from "../lib/issues";
import { ReadOnlyNote, useCan } from "../components/me";
import { DataHead } from "./Data";

type Kind = ReviewKind;
type View = "queue" | "done" | "issues";
const KINDS: { key: Kind; label: string }[] = [
  { key: "cap", label: "Suspect caps" },
  { key: "price", label: "Suspect prices" },
  { key: "split", label: "Mismatched splits" },
];
type Verdict = { kind: Kind; sid: number; symbol: string | null; day: string; last_day?: string; verdict: "real" | "wrong" };

export default function DataReview() {
  // kind and view go in the address, so other pages (the blocked card, the issue queue) can link straight to a queue
  const [sp, setSp] = useSearchParams();
  const kind = (KINDS.some((k) => k.key === sp.get("kind")) ? sp.get("kind") : "cap") as Kind;
  const view = (["queue", "done", "issues"].includes(sp.get("view") ?? "") ? sp.get("view") : "queue") as View;
  const go = (next: { kind?: Kind; view?: View }) => setSp({ kind: next.kind ?? kind, view: next.view ?? view }, { replace: true });
  const canWrite = useCan("write");
  return (
    <>
      <DataHead lede="Look at suspect market caps, prices and mismatched splits, and judge each real or wrong. Caps and prices judged wrong are left out of every read; a judged split no longer blocks the update." />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <Tools>
            <Segmented
              value={view}
              onChange={(v) => go({ view: v })}
              options={[
                { key: "queue", label: "To review" },
                { key: "done", label: "Judged" },
                { key: "issues", label: "Data issues" },
              ]}
            />
            {view !== "issues" && (
              <Segmented value={kind} onChange={(k) => go({ kind: k })} options={KINDS} />
            )}
            {!canWrite && <ReadOnlyNote what="record verdicts or handle issues" />}
          </Tools>
          {view === "queue" && <Queue kind={kind} />}
          {view === "done" && <Done kind={kind} />}
          {view === "issues" && <IssueQueue />}
        </div>
      </PageSection>
    </>
  );
}

function Queue({ kind }: { kind: Kind }) {
  const q = useApi<Suspects>(`/data/suspects?kind=${kind}`);
  const canWrite = useCan("write");
  const [open, setOpen] = useState<Suspect>();
  const [judge, setJudge] = useState<Verdict>();
  return (
    <Load q={q} what="suspect values">
      {(d) => (
        <div className="cx-stack">
          <p className="ui-meta">
            {kind === "split"
              ? !d.suspects.length
                ? "No splits waiting for a verdict (judged ones are under “Judged”)."
                : `The last data update was blocked by ${d.suspects.length} split(s) (the raw price did not jump by the ratio on the split date). Click a row to see 30 days either side. Once judged (real or wrong), the next update lets it through.`
              : `${d.suspects.length} unjudged stretch(es)${d.since ? ` since ${d.since}` : ""} (consecutive suspect trading days count as one). Click a row to see 30 days either side. For older ones use ql data suspects --from <date>.`}
          </p>
          <DataTable
            rows={d.suspects}
            rowKey={(s) => `${s.sid}|${s.date}`}
            onRowClick={setOpen}
            selected={(s) => s === open}
            limit={200}
            empty={kind === "split" ? "The last split check blocked no splits." : "No suspect values to review."}
            cols={[
              {
                key: "symbol",
                title: "Symbol",
                render: (s) => (
                  <Link to={`/data/securities/${s.symbol}`} onClick={(e) => e.stopPropagation()} className="num c-accent-ink">
                    {s.symbol ?? s.sid}
                  </Link>
                ),
              },
              { key: "date", title: kind === "split" ? "Split date" : "Date", width: 220, render: (s) => <span className="num">{s.date}{s.days > 1 && ` → ${s.last_date}`}</span> },
              ...(kind === "split" ? [] : [{ key: "days" as const, title: "Days", num: true, width: 64 }]),
              { key: "value", title: { cap: "Market cap", price: "Price", split: "Ratio" }[kind], num: true, width: 110, render: (s) => (kind === "cap" ? money(s.value) : num(s.value)) },
              { key: "reason", title: kind === "split" ? "What doesn't match" : "Why suspect", sort: false, wrap: true },
              {
                key: "act",
                title: "",
                sort: false,
                render: (s) =>
                  canWrite ? (
                    <span className="cx-inline" onClick={(e) => e.stopPropagation()}>
                      <Chip onClick={() => setJudge({ kind, sid: s.sid, symbol: s.symbol, day: s.date, last_day: s.last_date, verdict: "real" })}>Real</Chip>
                      <Chip onClick={() => setJudge({ kind, sid: s.sid, symbol: s.symbol, day: s.date, last_day: s.last_date, verdict: "wrong" })}>Wrong</Chip>
                    </span>
                  ) : null,
              },
            ]}
          />
          {open && <Around kind={kind} s={open} />}
          {judge && (
            <JudgeDialog
              v={judge}
              onClose={() => setJudge(undefined)}
              onDone={() => {
                setOpen(undefined);
                q.reload();
              }}
            />
          )}
        </div>
      )}
    </Load>
  );
}

function Around({ kind, s }: { kind: Kind; s: Suspect }) {
  const q = useApi<Window>(`/data/window?kind=${kind}&sid=${s.sid}&day=${s.date}&last_day=${s.last_date}`);
  return (
    <Load q={q} what="30 days either side">
      {(w) => (
        <div className="cx-cols-2 grid-2">
          <Lines
            title={`${w.symbol ?? s.sid} close (raw)`}
            note={`${w.first} → ${w.last}; suspect: ${s.date}${s.days > 1 ? ` → ${s.last_date}` : ""}`}
            size="sm"
            data={w.series.map((r) => ({ x: r.date, close: r.close }))}
            lines={[{ key: "close", name: "Close" }]}
          />
          <Lines
            title="Market cap ($B)"
            size="sm"
            data={w.series.map((r) => ({ x: r.date, cap: r.market_cap == null ? null : r.market_cap / 1e9 }))}
            lines={[{ key: "cap", name: "Market cap" }]}
          />
        </div>
      )}
    </Load>
  );
}

function JudgeDialog({ v, onClose, onDone }: { v: Verdict; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [note, setNote] = useState("");
  const span = v.last_day && v.last_day !== v.day ? `${v.day} → ${v.last_day}` : v.day;
  return (
    <ConfirmDialog
      title={`${v.symbol ?? v.sid} ${span}: ${v.verdict === "real" ? "real" : "wrong"}`}
      confirm="Record verdict"
      danger={v.verdict === "wrong"}
      onClose={onClose}
      onConfirm={async () => {
        const r = await post<{ days: number }>("/data/reviews", { kind: v.kind, sid: v.sid, day: v.day, last_day: v.last_day, verdict: v.verdict, note });
        toast(`Recorded the verdict for ${r.days} trading day(s)`);
        onDone();
      }}
    >
      <p className="ui-muted">
        {v.kind === "split"
          ? v.verdict === "wrong"
            ? "Wrong: FMP got this split wrong. The split check stops blocking it and the next data update goes through. The data itself is not changed; fixing it is a separate job."
            : "Real: the split did happen; FMP's date or prices just don't line up. The split check stops blocking it and the next data update goes through. The data itself is not changed."
          : v.verdict === "wrong"
            ? "Wrong: this value is dropped for these days whenever data is read (factors and strategies never see it)."
            : "Real: the value is right (something big really happened). No more alerts for it."}
        {v.last_day && v.last_day !== v.day && " Every trading day in this stretch gets the same verdict."}
      </p>
      <Field label="Note (optional)">
        <input value={note} onChange={(e) => setNote(e.target.value)} style={textStyle} />
      </Field>
    </ConfirmDialog>
  );
}

function Done({ kind }: { kind: Kind }) {
  const q = useApi<Reviews>(`/data/reviews?kind=${kind}`);
  const [judge, setJudge] = useState<Verdict>();
  const canWrite = useCan("write");
  return (
    <Load q={q} what="verdicts">
      {(d) => (
        <>
          <DataTable
            rows={d.reviews}
            rowKey={(r) => `${r.sid}|${r.day}`}
            empty="Nothing judged yet."
            cols={[
              { key: "symbol", title: "Symbol", render: (r) => <span className="num">{r.symbol ?? r.sid}</span> },
              { key: "day", title: "Date", render: (r) => <span className="num">{r.day}</span> },
              { key: "verdict", title: "Verdict", render: (r) => <Pill tone={r.verdict === "real" ? "up" : "down"}>{r.verdict === "real" ? "Real" : "Wrong"}</Pill> },
              { key: "note", title: "Note", wrap: true },
              { key: "set_by", title: "Judged by", color: "var(--muted)" },
              { key: "set_at", title: "Time", num: true, render: (r) => time(r.set_at) },
              {
                key: "act",
                title: "",
                sort: false,
                render: (r) =>
                  canWrite ? (
                    <Chip onClick={() => setJudge({ kind: r.kind, sid: r.sid, symbol: r.symbol ?? null, day: r.day, verdict: r.verdict === "real" ? "wrong" : "real" })}>
                      Change to {r.verdict === "real" ? "wrong" : "real"}
                    </Chip>
                  ) : null,
              },
            ]}
          />
          {judge && <JudgeDialog v={judge} onClose={() => setJudge(undefined)} onDone={q.reload} />}
        </>
      )}
    </Load>
  );
}

const ISSUE_STATUS = { open: "Open", resolved: "Resolved", ignored: "Ignored" } as const;

function IssueQueue() {
  const [status, setStatus] = useState<"open" | "all">("open");
  const q = useApi<Issues>(`/data/issues?status=${status}`);
  const [act, setAct] = useState<{ issue: Issue; status: "resolved" | "ignored" | "open" }>();
  const canWrite = useCan("write");
  const toast = useToast();
  const [note, setNote] = useState("");
  return (
    <div className="cx-stack">
      <div>
        <Segmented
          value={status}
          onChange={setStatus}
          options={[
            { key: "open", label: "Open" },
            { key: "all", label: "All" },
          ]}
        />
      </div>
      <Load q={q} what="issues">
        {(d) => (
          <DataTable
            rows={d.issues}
            rowKey={(x) => String(x.id)}
            empty="No issues to handle."
            cols={[
              { key: "id", title: "#", num: true },
              { key: "kind", title: "Kind", render: (x) => issueKind(x.kind) },
              {
                key: "symbol",
                title: "Security",
                render: (x) =>
                  x.sid == null ? (
                    "—"
                  ) : (
                    <Link to={`/data/securities/${x.symbol ?? x.sid}`} className="num c-accent-ink">
                      {x.symbol ?? `sid ${x.sid}`}
                    </Link>
                  ),
              },
              { key: "detail", title: "Detail", sort: false, wrap: true, render: (x) => <span className="num">{issueDetail(x.detail)}</span> },
              { key: "status", title: "Status", render: (x) => <Pill tone={x.status === "open" ? "warn" : "muted"}>{ISSUE_STATUS[x.status]}</Pill> },
              { key: "created_at", title: "Found", num: true, render: (x) => time(x.created_at) },
              {
                key: "act",
                title: "",
                sort: false,
                render: (x) =>
                  !canWrite ? null : x.status === "open" ? (
                    <span className="cx-inline">
                      <Chip onClick={() => setAct({ issue: x, status: "resolved" })}>Resolve</Chip>
                      <Chip onClick={() => setAct({ issue: x, status: "ignored" })}>Ignore</Chip>
                    </span>
                  ) : (
                    <Chip onClick={() => setAct({ issue: x, status: "open" })}>Reopen</Chip>
                  ),
              },
            ]}
          />
        )}
      </Load>
      {act && (
        <ConfirmDialog
          title={`Issue #${act.issue.id}: ${{ resolved: "mark resolved", ignored: "ignore", open: "reopen" }[act.status]}`}
          onClose={() => setAct(undefined)}
          onConfirm={async () => {
            await post(`/data/issues/${act.issue.id}`, { status: act.status, note });
            toast("Updated");
            setNote("");
            q.reload();
          }}
        >
          <Field label="Note (optional)">
            <input value={note} onChange={(e) => setNote(e.target.value)} style={textStyle} />
          </Field>
        </ConfirmDialog>
      )}
    </div>
  );
}
