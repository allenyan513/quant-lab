/** 模型：两个产品各一栏，每个模型的说明、当前角色和角色的历史。操作都要确认；设为主模型要手打一遍版本号。 */
import { useState } from "react";
import { post } from "../api/client";
import { useApi } from "../api/hooks";
import type { Model, Models as M, Product } from "../api/types";
import { ConfirmDialog } from "../components/Dialog";
import { useToast } from "../components/Toast";
import { Empty, Load } from "../components/states";
import { PageHead, Pill } from "../components/ui";
import { day } from "../lib/format";
import { PRODUCT_NAME, ROLE_NAME } from "../lib/grades";

type Action = { kind: "primary" | "shadow" | "end"; model: Model };

function addDays(d: string, n: number): string {
  const t = new Date(`${d}T12:00:00Z`);
  t.setUTCDate(t.getUTCDate() + n);
  return t.toISOString().slice(0, 10);
}

const open = (m: Model) => m.assignments.find((a) => a.effective_to === null);

export default function Models() {
  const q = useApi<M>("/models");
  const [action, setAction] = useState<Action>();
  return (
    <>
      <PageHead title="模型" sub="谁在哪段时间是主模型、影子，都查得到；什么都不改写，只追加" />
      <Load q={q} rows={8}>
        {(d) => (
          <div className="grid2">
            {(["grades", "grades_short"] as Product[]).map((p) => {
              const models = d.models.filter((m) => m.product === p);
              return (
                <div key={p} className="stack">
                  <h2>{PRODUCT_NAME[p]}</h2>
                  {!models.length && <Empty>还没有登记模型（命令行 ql admin add-model）。</Empty>}
                  {models.map((m) => (
                    <ModelCard key={m.model_version} m={m} onAction={(kind) => setAction({ kind, model: m })} />
                  ))}
                </div>
              );
            })}
          </div>
        )}
      </Load>
      {action && q.data && <ActionDialog action={action} all={q.data} onClose={() => setAction(undefined)} onDone={q.reload} />}
    </>
  );
}

function ModelCard({ m, onAction }: { m: Model; onAction: (k: Action["kind"]) => void }) {
  const current = open(m);
  return (
    <div className="panel">
      <div className="panel-head">
        <h2 className="num">{m.model_version}</h2>
        <div className="inline">
          {m.role ? <Pill cls={m.role === "primary" ? "ok" : "wip"}>今天：{ROLE_NAME[m.role] ?? m.role}</Pill> : <Pill>今天没有角色</Pill>}
          {m.upcoming.map((u) => (
            <Pill key={u.effective_from} cls="warn">
              {u.effective_from} 起{ROLE_NAME[u.role] ?? u.role}
            </Pill>
          ))}
        </div>
      </div>
      <div className="muted" style={{ marginBottom: 8 }}>
        {m.description || "（没有说明）"}
      </div>
      <div className="meta" style={{ marginBottom: 10 }}>
        股票池 {m.universe} · 输出格式 schema {m.schema_version}
        {m.model_file && (
          <>
            {" "}
            · 文件 <code>{m.model_file}</code>
          </>
        )}
      </div>
      <div className="table-wrap">
        <table>
          <thead>
            <tr>
              <th>角色</th>
              <th>从</th>
              <th>到</th>
              <th>谁设的</th>
              <th>说明</th>
            </tr>
          </thead>
          <tbody>
            {m.assignments.map((a, i) => (
              <tr key={i}>
                <td>{ROLE_NAME[a.role] ?? a.role}</td>
                <td className="num">{a.effective_from}</td>
                <td className="num">{a.effective_to ?? "（还在生效）"}</td>
                <td>{a.set_by}</td>
                <td className="wrap">{a.note}</td>
              </tr>
            ))}
            {!m.assignments.length && (
              <tr>
                <td colSpan={5} className="muted">
                  还没有过角色
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <div className="inline" style={{ marginTop: 12 }}>
        {current?.role !== "primary" && (
          <button className="primary" onClick={() => onAction("primary")}>
            设为主模型
          </button>
        )}
        {!current && <button onClick={() => onAction("shadow")}>加为影子</button>}
        {current && <button onClick={() => onAction("end")}>结束角色</button>}
      </div>
    </div>
  );
}

function ActionDialog({ action, all, onClose, onDone }: { action: Action; all: M; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const m = action.model;
  const [from, setFrom] = useState(addDays(all.today, 1));
  const [lastDay, setLastDay] = useState(all.today);
  const [note, setNote] = useState("");
  const [confirm, setConfirm] = useState("");
  const primary = all.models.find((x) => x.product === m.product && open(x)?.role === "primary");
  const own = open(m);
  const prev = addDays(from, -1);

  if (action.kind === "primary") {
    return (
      <ConfirmDialog
        title={`把 ${m.model_version} 设为${PRODUCT_NAME[m.product]}的主模型`}
        confirm="设为主模型"
        danger
        ready={confirm.trim() === m.model_version && !!from}
        onClose={onClose}
        onConfirm={async () => {
          await post(`/models/${encodeURIComponent(m.model_version)}/primary`, { effective_from: from, note, confirm: confirm.trim() });
          toast(`${m.model_version} 从 ${from} 起是主模型`);
          onDone();
        }}
      >
        <label className="field">
          从哪天起生效
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <ul className="checklist">
          <li>· {m.model_version} 从 {day(from)} 起是主模型，网站从那天起拿它的评级。</li>
          {primary && primary.model_version !== m.model_version && (
            <li>· 现在的主模型 {primary.model_version} 的角色在 {prev} 结束，之后没有角色（想继续跑它就再加成影子）。</li>
          )}
          {own && <li>· {m.model_version} 自己现在的{ROLE_NAME[own.role]}角色也在 {prev} 结束。</li>}
        </ul>
        <label className="field">
          说明（可选）
          <input value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
        <label className="field">
          手打一遍版本号 {m.model_version} 来确认
          <input value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" />
        </label>
      </ConfirmDialog>
    );
  }
  if (action.kind === "shadow") {
    return (
      <ConfirmDialog
        title={`把 ${m.model_version} 加为影子`}
        confirm="加为影子"
        ready={!!from}
        onClose={onClose}
        onConfirm={async () => {
          await post(`/models/${encodeURIComponent(m.model_version)}/shadow`, { effective_from: from, note });
          toast(`${m.model_version} 从 ${from} 起是影子`);
          onDone();
        }}
      >
        <label className="field">
          从哪天起生效
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} />
        </label>
        <div className="muted">影子模型每天和主模型一起跑、一起发布，但网站默认不用它。不结束任何别的角色。</div>
        <label className="field">
          说明（可选）
          <input value={note} onChange={(e) => setNote(e.target.value)} />
        </label>
      </ConfirmDialog>
    );
  }
  return (
    <ConfirmDialog
      title={`结束 ${m.model_version} 的角色`}
      confirm="结束角色"
      danger
      ready={!!lastDay}
      onClose={onClose}
      onConfirm={async () => {
        await post(`/models/${encodeURIComponent(m.model_version)}/end`, { last_day: lastDay });
        toast(`${m.model_version} 的角色到 ${lastDay} 为止`);
        onDone();
      }}
    >
      <label className="field">
        最后一天（含）
        <input type="date" value={lastDay} onChange={(e) => setLastDay(e.target.value)} />
      </label>
      <div className="muted">
        {m.model_version} 现在是{own ? ROLE_NAME[own.role] : "—"}（从 {own?.effective_from} 起），保持到 {day(lastDay)}，之后没有角色。
        {own?.role === "primary" && <strong className="down"> 它是主模型：结束后那个产品就没有主模型了，网站拿不到新评级。</strong>}
      </div>
    </ConfirmDialog>
  );
}
