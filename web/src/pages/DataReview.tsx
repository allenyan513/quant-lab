/** 复核：可疑市值、可疑价格、对不上的拆股三个队列（判"是真的"或"是错的"，连着几天的一段一起判）；
 *  已判的可以查、可以改；数据问题的队列（新证券、推断出来的代码变更、拆股待定、缺汇率……），标记已处理或忽略。
 *  对不上的拆股会卡住整个数据更新：判过（不论真假）下一次更新就放行，数据本身不改。 */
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
import { DataHead } from "./Data";

type Kind = ReviewKind;
type View = "queue" | "done" | "issues";
const KINDS: { key: Kind; label: string }[] = [
  { key: "cap", label: "可疑市值" },
  { key: "price", label: "可疑价格" },
  { key: "split", label: "对不上的拆股" },
];
type Verdict = { kind: Kind; sid: number; symbol: string | null; day: string; last_day?: string; verdict: "real" | "wrong" };

export default function DataReview() {
  // 地址里带上 kind、view，别的页面（卡住了的卡片、问题队列）可以直接链到某个队列
  const [sp, setSp] = useSearchParams();
  const kind = (KINDS.some((k) => k.key === sp.get("kind")) ? sp.get("kind") : "cap") as Kind;
  const view = (["queue", "done", "issues"].includes(sp.get("view") ?? "") ? sp.get("view") : "queue") as View;
  const go = (next: { kind?: Kind; view?: View }) => setSp({ kind: next.kind ?? kind, view: next.view ?? view }, { replace: true });
  return (
    <>
      <DataHead lede="看一眼可疑的市值、价格和对不上的拆股，判是真的还是错的；判为错的市值和价格不再参与评级，判过的拆股不再卡住更新" />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <Tools>
            <Segmented
              value={view}
              onChange={(v) => go({ view: v })}
              options={[
                { key: "queue", label: "待复核" },
                { key: "done", label: "已判的" },
                { key: "issues", label: "数据问题" },
              ]}
            />
            {view !== "issues" && (
              <Segmented value={kind} onChange={(k) => go({ kind: k })} options={KINDS} />
            )}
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
  const [open, setOpen] = useState<Suspect>();
  const [judge, setJudge] = useState<Verdict>();
  return (
    <Load q={q} what="可疑值">
      {(d) => (
        <div className="cx-stack">
          <p className="ui-meta">
            {kind === "split"
              ? !d.suspects.length
                ? "没有等着判的拆股（判过的在“已判的”里）。"
                : `最近一次数据更新被 ${d.suspects.length} 次拆股卡住（拆股日的原始价没有按比例跳变）。点一行看前后 30 天；判过（不论真假）下一次更新就放行。`
              : `${d.since ? `${d.since} 以来` : ""}没判过的 ${d.suspects.length} 段（连着几个交易日都可疑的算一段）。点一行看前后 30 天。更早的用命令行 ql data suspects --from <日期>。`}
          </p>
          <DataTable
            rows={d.suspects}
            rowKey={(s) => `${s.sid}|${s.date}`}
            onRowClick={setOpen}
            selected={(s) => s === open}
            limit={200}
            empty={kind === "split" ? "最近一次拆股检查没有卡住的拆股。" : "没有待复核的可疑值。"}
            cols={[
              {
                key: "symbol",
                title: "代码",
                render: (s) => (
                  <Link to={`/data/securities/${s.symbol}`} onClick={(e) => e.stopPropagation()} className="num c-accent-ink">
                    {s.symbol ?? s.sid}
                  </Link>
                ),
              },
              { key: "date", title: kind === "split" ? "拆股日" : "日期", width: 220, render: (s) => <span className="num">{s.date}{s.days > 1 && ` → ${s.last_date}`}</span> },
              ...(kind === "split" ? [] : [{ key: "days" as const, title: "天数", num: true, width: 64 }]),
              { key: "value", title: { cap: "市值", price: "价格", split: "比例" }[kind], num: true, width: 110, render: (s) => (kind === "cap" ? money(s.value) : num(s.value)) },
              { key: "reason", title: kind === "split" ? "哪里对不上" : "为什么可疑", sort: false, wrap: true },
              {
                key: "act",
                title: "",
                sort: false,
                render: (s) => (
                  <span className="cx-inline" onClick={(e) => e.stopPropagation()}>
                    <Chip onClick={() => setJudge({ kind, sid: s.sid, symbol: s.symbol, day: s.date, last_day: s.last_date, verdict: "real" })}>是真的</Chip>
                    <Chip onClick={() => setJudge({ kind, sid: s.sid, symbol: s.symbol, day: s.date, last_day: s.last_date, verdict: "wrong" })}>是错的</Chip>
                  </span>
                ),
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
    <Load q={q} what="前后 30 天">
      {(w) => (
        <div className="cx-cols-2 grid-2">
          <Lines
            title={`${w.symbol ?? s.sid} 的收盘价（原始）`}
            note={`${w.first} → ${w.last}；可疑的是 ${s.date}${s.days > 1 ? ` → ${s.last_date}` : ""}`}
            size="sm"
            data={w.series.map((r) => ({ x: r.date, close: r.close }))}
            lines={[{ key: "close", name: "收盘价" }]}
          />
          <Lines
            title="市值（十亿美元）"
            size="sm"
            data={w.series.map((r) => ({ x: r.date, cap: r.market_cap == null ? null : r.market_cap / 1e9 }))}
            lines={[{ key: "cap", name: "市值" }]}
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
      title={`${v.symbol ?? v.sid} ${span}：${v.verdict === "real" ? "是真的" : "是错的"}`}
      confirm="记下判决"
      danger={v.verdict === "wrong"}
      onClose={onClose}
      onConfirm={async () => {
        const r = await post<{ days: number }>("/data/reviews", { kind: v.kind, sid: v.sid, day: v.day, last_day: v.last_day, verdict: v.verdict, note });
        toast(`记下了 ${r.days} 个交易日的判决`);
        onDone();
      }}
    >
      <p className="ui-muted">
        {v.kind === "split"
          ? v.verdict === "wrong"
            ? "判为“错”：FMP 记错了这次拆股。拆股检查不再拦它，下一次数据更新放行；数据本身不改，要修得另外处理。"
            : "判为“真”：拆股确实发生了，只是 FMP 的日子或价格没对齐。拆股检查不再拦它，下一次数据更新放行；数据本身不改。"
          : v.verdict === "wrong"
            ? "判为“错”：这段日子的这个值以后读数据时会被剔除（因子和评级都看不到它）。"
            : "判为“真”：这个值是对的（比如真的发生了大事），以后不再提醒。"}
        {v.last_day && v.last_day !== v.day && " 这一段里的每个交易日都记同一个判决。"}
      </p>
      <Field label="备注（可选）">
        <input value={note} onChange={(e) => setNote(e.target.value)} style={textStyle} />
      </Field>
    </ConfirmDialog>
  );
}

function Done({ kind }: { kind: Kind }) {
  const q = useApi<Reviews>(`/data/reviews?kind=${kind}`);
  const [judge, setJudge] = useState<Verdict>();
  return (
    <Load q={q} what="判决">
      {(d) => (
        <>
          <DataTable
            rows={d.reviews}
            rowKey={(r) => `${r.sid}|${r.day}`}
            empty="还没有判过。"
            cols={[
              { key: "symbol", title: "代码", render: (r) => <span className="num">{r.symbol ?? r.sid}</span> },
              { key: "day", title: "日期", render: (r) => <span className="num">{r.day}</span> },
              { key: "verdict", title: "判决", render: (r) => <Pill tone={r.verdict === "real" ? "up" : "down"}>{r.verdict === "real" ? "是真的" : "是错的"}</Pill> },
              { key: "note", title: "备注", wrap: true },
              { key: "set_by", title: "谁判的", color: "var(--muted)" },
              { key: "set_at", title: "时间", num: true, render: (r) => time(r.set_at) },
              {
                key: "act",
                title: "",
                sort: false,
                render: (r) => (
                  <Chip onClick={() => setJudge({ kind: r.kind, sid: r.sid, symbol: r.symbol ?? null, day: r.day, verdict: r.verdict === "real" ? "wrong" : "real" })}>
                    改成{r.verdict === "real" ? "错的" : "真的"}
                  </Chip>
                ),
              },
            ]}
          />
          {judge && <JudgeDialog v={judge} onClose={() => setJudge(undefined)} onDone={q.reload} />}
        </>
      )}
    </Load>
  );
}

const ISSUE_STATUS = { open: "没处理", resolved: "已处理", ignored: "忽略" } as const;

function IssueQueue() {
  const [status, setStatus] = useState<"open" | "all">("open");
  const q = useApi<Issues>(`/data/issues?status=${status}`);
  const [act, setAct] = useState<{ issue: Issue; status: "resolved" | "ignored" | "open" }>();
  const toast = useToast();
  const [note, setNote] = useState("");
  return (
    <div className="cx-stack">
      <div>
        <Segmented
          value={status}
          onChange={setStatus}
          options={[
            { key: "open", label: "没处理的" },
            { key: "all", label: "全部" },
          ]}
        />
      </div>
      <Load q={q} what="问题">
        {(d) => (
          <DataTable
            rows={d.issues}
            rowKey={(x) => String(x.id)}
            empty="没有要处理的问题。"
            cols={[
              { key: "id", title: "#", num: true },
              { key: "kind", title: "种类", render: (x) => issueKind(x.kind) },
              {
                key: "symbol",
                title: "证券",
                render: (x) =>
                  x.sid == null ? (
                    "—"
                  ) : (
                    <Link to={`/data/securities/${x.symbol ?? x.sid}`} className="num c-accent-ink">
                      {x.symbol ?? `sid ${x.sid}`}
                    </Link>
                  ),
              },
              { key: "detail", title: "详情", sort: false, wrap: true, render: (x) => <span className="num">{issueDetail(x.detail)}</span> },
              { key: "status", title: "状态", render: (x) => <Pill tone={x.status === "open" ? "warn" : "muted"}>{ISSUE_STATUS[x.status]}</Pill> },
              { key: "created_at", title: "发现于", num: true, render: (x) => time(x.created_at) },
              {
                key: "act",
                title: "",
                sort: false,
                render: (x) =>
                  x.status === "open" ? (
                    <span className="cx-inline">
                      <Chip onClick={() => setAct({ issue: x, status: "resolved" })}>已处理</Chip>
                      <Chip onClick={() => setAct({ issue: x, status: "ignored" })}>忽略</Chip>
                    </span>
                  ) : (
                    <Chip onClick={() => setAct({ issue: x, status: "open" })}>重新打开</Chip>
                  ),
              },
            ]}
          />
        )}
      </Load>
      {act && (
        <ConfirmDialog
          title={`问题 #${act.issue.id}：${{ resolved: "标记已处理", ignored: "忽略", open: "重新打开" }[act.status]}`}
          onClose={() => setAct(undefined)}
          onConfirm={async () => {
            await post(`/data/issues/${act.issue.id}`, { status: act.status, note });
            toast("已更新");
            setNote("");
            q.reload();
          }}
        >
          <Field label="备注（可选）">
            <input value={note} onChange={(e) => setNote(e.target.value)} style={textStyle} />
          </Field>
        </ConfirmDialog>
      )}
    </div>
  );
}
