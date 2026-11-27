/** The "data is blocked" card: when a blocking check of the daily update fails and the data is not committed, says which check, which security, and how to let it through.
 * Shows nothing when nothing is blocked. One sits on top of the overview and each data tab (GET /api/data/blocked). */
import { Link } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Blocked, BlockedCheck, Release } from "../api/types";
import { Panel, PanelHead, Pill } from "../design/ui";
import { day, num, time } from "../lib/format";
import { issueDetail, issueKind } from "../lib/issues";

const FIX: Record<BlockedCheck["fix"], { label: string; tone: "accent" | "warn" | "down" }> = {
  review: { label: "Needs review", tone: "accent" },
  wait: { label: "Waiting on FMP", tone: "warn" },
  code: { label: "Needs a code fix", tone: "down" },
};
const VERDICT = { real: "Reviewed: real", wrong: "Reviewed: wrong" } as const;

export function BlockedCard() {
  const q = useApi<Blocked>("/data/blocked", { refresh: 60 });
  const b = q.data?.blocked;
  if (!b) return null;
  return (
    <Panel flush>
      <PanelHead title={`Data is blocked: the ${b.day} update was not committed, so no results are written`} note={`${b.attempts} failed attempts · last ${time(b.last_failed_at)}`} />
      <div className="cx-pad cx-stack">
        {b.checks.map((c) => (
          <div key={c.name} className="cx-stack-sm">
            <div className="cx-inline">
              <Pill tone={FIX[c.fix].tone}>{FIX[c.fix].label}</Pill>
              <span className="num">{c.name}</span>
            </div>
            <p className="ui-muted">{c.detail}</p>
            <p>
              How to unblock: {c.how}
              {c.fix === "review" && (
                <>
                  {" "}
                  <Link to="/data/review?kind=split&view=queue" className="c-accent-ink">
                    Review →
                  </Link>
                </>
              )}
            </p>
            {c.items.length > 0 && (
              <div className="cx-stack-sm">
                {c.items.map((i) => (
                  <div key={`${i.kind}|${i.sid}|${i.day}`} className="cx-stack-sm">
                    <div className="cx-inline">
                      <Link to={`/data/securities/${i.symbol ?? i.sid}`} className="num c-accent-ink">
                        {i.symbol ?? `sid ${i.sid}`}
                      </Link>
                      <span className="num">{i.day}</span>
                      <span className="ui-meta">
                        Ratio <span className="num">{num(i.ratio)}</span>; adjusted, it is <span className="num">{num(i.move)}</span>× the day before
                      </span>
                      <Pill tone={i.verdict ? "up" : "warn"}>{i.verdict ? VERDICT[i.verdict] : "Not reviewed"}</Pill>
                    </div>
                    {i.issues.map((x) => (
                      <Link key={x.id} to="/data/review?view=issues" className="ui-meta">
                        Open issue on the same security #{x.id}: {issueKind(x.kind)} (<span className="num">{day(x.created_at)}</span>) {issueDetail(x.detail)} →
                      </Link>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}
        <When release={b.release} pending={b.pending} needsCode={b.checks.some((c) => c.fix === "code")} />
      </div>
    </Panel>
  );
}

/** When a verdict takes effect and which days need a manual backfill (in what order). Times are US Eastern. */
function When({ release: r, pending, needsCode }: { release: Release; pending: number; needsCode: boolean }) {
  const run = r.next_run.slice(5, 16).replace("T", " ");
  return (
    <div className="cx-stack-sm">
      <div className="cx-inline">
        <Pill tone="muted">When it takes effect</Pill>
      </div>
      <p>
        {needsCode
          ? "One check needs a code fix: once the fix is merged into main, the next scheduled run unblocks it."
          : pending
            ? `${pending} still to review. After that, the next scheduled run (about ${run} ET) retries the data update and, once unblocked, writes the results for ${r.next_as_of}.`
            : `The next scheduled run (about ${run} ET) retries the data update and, once unblocked, writes the results for ${r.next_as_of}. GitHub schedules often start a few minutes to half an hour late.`}
      </p>
      {r.manual.length > 0 && (
        <p>
          The schedule won't backfill results for these days; after unblocking, run them by hand:
          <a href={r.actions_url} target="_blank" rel="noreferrer" className="c-accent-ink">
            Actions → daily → Run workflow
          </a>
          , one grading day at a time, in this order: <span className="num">{r.manual.join(" → ")}</span>.
          Run the latest day first: it fetches all the data at once, and the earlier days skip the fetch. If you don't want to wait for the schedule, you can start with the latest day now.
        </p>
      )}
    </div>
  );
}
