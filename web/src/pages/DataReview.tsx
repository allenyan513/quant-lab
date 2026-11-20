/** 复核：可疑市值和可疑价格两个队列（判"是真的"或"是错的"，连着几天的一段一起判）；已判的可以查、可以改；
 *  证券对照的问题队列（新证券、推断出来的代码变更），标记已处理或忽略。 */
import { useState } from "react";
import { Link } from "react-router-dom";
import { post } from "../api/client";
import { useApi } from "../api/hooks";
import type { Issue, Issues, Reviews, Suspect, Suspects, Window } from "../api/types";
import { Lines } from "../charts";
import { ConfirmDialog } from "../components/Dialog";
import { Table } from "../components/Table";
import { useToast } from "../components/Toast";
import { Load } from "../components/states";
import { PageHead, Pill, Seg, Tabs } from "../components/ui";
import { money, num, time } from "../lib/format";
import { DATA_TABS } from "./Data";

type Kind = "cap" | "price";
type Verdict = { kind: Kind; sid: number; symbol: string | null; day: string; last_day?: string; verdict: "real" | "wrong" };

export default function DataReview() {
  const [kind, setKind] = useState<Kind>("cap");
  const [view, setView] = useState<"queue" | "done" | "issues">("queue");
  return (
    <>
      <PageHead title="数据" sub="判为“错”的值，读数据时会被剔除（因子和评级都用不到它）" />
      <Tabs items={DATA_TABS} />
      <div className="toolbar">
        <Seg
          value={view}
          onChange={setView}
          options={[
            { value: "queue", label: "待复核" },
            { value: "done", label: "已判的" },
            { value: "issues", label: "证券对照的问题" },
          ]}
        />
        {view !== "issues" && (
          <Seg
            value={kind}
            onChange={setKind}
            options={[
              { value: "cap", label: "可疑市值" },
              { value: "price", label: "可疑价格" },
            ]}
          />
        )}
      </div>
      {view === "queue" && <Queue kind={kind} />}
      {view === "done" && <Done kind={kind} />}
      {view === "issues" && <IssueQueue />}
    </>
  );
}

function Queue({ kind }: { kind: Kind }) {
  const q = useApi<Suspects>(`/data/suspects?kind=${kind}`);
  const [open, setOpen] = useState<Suspect>();
  const [judge, setJudge] = useState<Verdict>();
  return (
    <Load q={q} rows={8}>
      {(d) => (
        <div className="stack">
          <div className="meta">没判过的 {d.suspects.length} 段（连着几个交易日都可疑的算一段）。点一行看前后 30 天。</div>
          <div className="panel flush">
            <Table
              rows={d.suspects}
              rowKey={(s) => `${s.sid}|${s.date}`}
              onRowClick={setOpen}
              selected={(s) => s === open}
              limit={200}
              empty="没有待复核的可疑值。"
              cols={[
                { key: "symbol", title: "代码", render: (s) => <Link to={`/data/securities/${s.symbol}`} onClick={(e) => e.stopPropagation()} className="num">{s.symbol ?? s.sid}</Link> },
                { key: "date", title: "日期", render: (s) => <span className="num">{s.date}{s.days > 1 && ` → ${s.last_date}`}</span> },
                { key: "days", title: "天数", num: true },
                { key: "value", title: kind === "cap" ? "市值" : "价格", num: true, render: (s) => (kind === "cap" ? money(s.value) : num(s.value)) },
                { key: "reason", title: "为什么可疑", sort: false, className: "wrap" },
                {
                  key: "act",
                  title: "",
                  sort: false,
                  render: (s) => (
                    <span className="inline" onClick={(e) => e.stopPropagation()}>
                      <button className="small" onClick={() => setJudge({ kind, sid: s.sid, symbol: s.symbol, day: s.date, last_day: s.last_date, verdict: "real" })}>
                        是真的
                      </button>
                      <button className="small" onClick={() => setJudge({ kind, sid: s.sid, symbol: s.symbol, day: s.date, last_day: s.last_date, verdict: "wrong" })}>
                        是错的
                      </button>
                    </span>
                  ),
                },
              ]}
            />
          </div>
          {open && <Around kind={kind} s={open} />}
          {judge && <JudgeDialog v={judge} onClose={() => setJudge(undefined)} onDone={() => { setOpen(undefined); q.reload(); }} />}
        </div>
      )}
    </Load>
  );
}

function Around({ kind, s }: { kind: Kind; s: Suspect }) {
  const q = useApi<Window>(`/data/window?kind=${kind}&sid=${s.sid}&day=${s.date}&last_day=${s.last_date}`);
  return (
    <Load q={q}>
      {(w) => (
        <div className="grid2">
          <Lines
            title={`${w.symbol ?? s.sid} 的收盘价（原始）`}
            note={`${w.first} → ${w.last}；可疑的是 ${s.date}${s.days > 1 ? ` → ${s.last_date}` : ""}`}
            size="small"
            data={w.series.map((r) => ({ x: r.date, close: r.close }))}
            lines={[{ key: "close", name: "收盘价" }]}
          />
          <Lines
            title="市值（十亿美元）"
            size="small"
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
      <div className="muted">
        {v.verdict === "wrong"
          ? "判为“错”：这段日子的这个值以后读数据时会被剔除（因子和评级都看不到它）。"
          : "判为“真”：这个值是对的（比如真的发生了大事），以后不再提醒。"}
        {v.last_day && v.last_day !== v.day && " 这一段里的每个交易日都记同一个判决。"}
      </div>
      <label className="field">
        备注（可选）
        <input value={note} onChange={(e) => setNote(e.target.value)} />
      </label>
    </ConfirmDialog>
  );
}

function Done({ kind }: { kind: Kind }) {
  const q = useApi<Reviews>(`/data/reviews?kind=${kind}`);
  const [judge, setJudge] = useState<Verdict>();
  return (
    <Load q={q}>
      {(d) => (
        <div className="panel flush">
          <Table
            rows={d.reviews}
            rowKey={(r) => `${r.sid}|${r.day}`}
            empty="还没有判过。"
            cols={[
              { key: "symbol", title: "代码", render: (r) => <span className="num">{r.symbol ?? r.sid}</span> },
              { key: "day", title: "日期", render: (r) => <span className="num">{r.day}</span> },
              { key: "verdict", title: "判决", render: (r) => <Pill cls={r.verdict === "real" ? "ok" : "bad"}>{r.verdict === "real" ? "是真的" : "是错的"}</Pill> },
              { key: "note", title: "备注", className: "wrap" },
              { key: "set_by", title: "谁判的" },
              { key: "set_at", title: "时间", render: (r) => <span className="num">{time(r.set_at)}</span> },
              {
                key: "act",
                title: "",
                sort: false,
                render: (r) => (
                  <button className="small" onClick={() => setJudge({ kind: r.kind, sid: r.sid, symbol: r.symbol ?? null, day: r.day, verdict: r.verdict === "real" ? "wrong" : "real" })}>
                    改成{r.verdict === "real" ? "错的" : "真的"}
                  </button>
                ),
              },
            ]}
          />
          {judge && <JudgeDialog v={judge} onClose={() => setJudge(undefined)} onDone={q.reload} />}
        </div>
      )}
    </Load>
  );
}

const ISSUE_KIND: Record<string, string> = { new_security: "新证券", symbol_change_inferred: "推断的代码变更", symbol_change: "代码变更", cik_conflict: "CIK 冲突", delisted: "退市" };

function IssueQueue() {
  const [status, setStatus] = useState<"open" | "all">("open");
  const q = useApi<Issues>(`/data/issues?status=${status}`);
  const [act, setAct] = useState<{ issue: Issue; status: "resolved" | "ignored" | "open" }>();
  const toast = useToast();
  const [note, setNote] = useState("");
  return (
    <div className="stack">
      <Seg value={status} onChange={setStatus} options={[{ value: "open", label: "没处理的" }, { value: "all", label: "全部" }]} />
      <Load q={q}>
        {(d) => (
          <div className="panel flush">
            <Table
              rows={d.issues}
              rowKey={(x) => String(x.id)}
              empty="没有要处理的问题。"
              cols={[
                { key: "id", title: "#", num: true },
                { key: "kind", title: "种类", render: (x) => ISSUE_KIND[x.kind] ?? x.kind },
                { key: "sid", title: "sid", num: true, render: (x) => x.sid ?? "—" },
                { key: "detail", title: "详情", sort: false, className: "wrap", render: (x) => <code className="meta">{Object.entries(x.detail).map(([k, v]) => `${k}: ${v}`).join(" · ")}</code> },
                { key: "status", title: "状态", render: (x) => <Pill cls={x.status === "open" ? "warn" : ""}>{{ open: "没处理", resolved: "已处理", ignored: "忽略" }[x.status]}</Pill> },
                { key: "created_at", title: "发现于", render: (x) => <span className="num">{time(x.created_at)}</span> },
                {
                  key: "act",
                  title: "",
                  sort: false,
                  render: (x) =>
                    x.status === "open" ? (
                      <span className="inline">
                        <button className="small" onClick={() => setAct({ issue: x, status: "resolved" })}>
                          已处理
                        </button>
                        <button className="small" onClick={() => setAct({ issue: x, status: "ignored" })}>
                          忽略
                        </button>
                      </span>
                    ) : (
                      <button className="small" onClick={() => setAct({ issue: x, status: "open" })}>
                        重新打开
                      </button>
                    ),
                },
              ]}
            />
          </div>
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
          <label className="field">
            备注（可选）
            <input value={note} onChange={(e) => setNote(e.target.value)} />
          </label>
        </ConfirmDialog>
      )}
    </div>
  );
}
