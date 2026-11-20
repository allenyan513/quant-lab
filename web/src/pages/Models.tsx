/** 模型：两个产品各一栏，每个模型的说明、当前角色和角色的历史。操作都要确认；设为主模型要手打一遍版本号。 */
import { useState } from "react";
import { post } from "../api/client";
import { useApi } from "../api/hooks";
import type { Model, Models as M, Product } from "../api/types";
import { Button, ConfirmDialog, fieldStyle, Load, textStyle, useToast } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Empty, Panel, PanelFoot, PanelHead, Pill, Td, Th } from "../design/ui";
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
      <PageHead title="模型" lede="谁在哪段时间是主模型、影子，都查得到：什么都不改写，只追加" />
      <PageSection pad="bottom">
        <Load q={q} what="模型">
          {(d) => (
            <div className="cx-cols-2 grid-2">
              {(["grades", "grades_short"] as Product[]).map((p) => {
                const models = d.models.filter((m) => m.product === p);
                return (
                  <div key={p} className="cx-stack">
                    <h2 className="ui-ph-t">{PRODUCT_NAME[p]}</h2>
                    {!models.length && (
                      <Panel flush>
                        <Empty>还没有登记模型（命令行 ql admin add-model）。</Empty>
                      </Panel>
                    )}
                    {models.map((m) => (
                      <ModelCard key={m.model_version} m={m} onAction={(kind) => setAction({ kind, model: m })} />
                    ))}
                  </div>
                );
              })}
            </div>
          )}
        </Load>
      </PageSection>
      {action && q.data && <ActionDialog action={action} all={q.data} onClose={() => setAction(undefined)} onDone={q.reload} />}
    </>
  );
}

function ModelCard({ m, onAction }: { m: Model; onAction: (k: Action["kind"]) => void }) {
  const current = open(m);
  return (
    <Panel flush>
      <PanelHead title={<span className="num">{m.model_version}</span>} note={m.description || "（没有说明）"}>
        {m.role ? <Pill tone={m.role === "primary" ? "up" : "accent"}>今天：{ROLE_NAME[m.role] ?? m.role}</Pill> : <Pill>今天没有角色</Pill>}
        {m.upcoming.map((u) => (
          <Pill key={u.effective_from} tone="warn">
            {u.effective_from} 起{ROLE_NAME[u.role] ?? u.role}
          </Pill>
        ))}
      </PanelHead>
      <div className="x-scroll">
        <table>
          <thead>
            <tr>
              <Th>角色</Th>
              <Th>从</Th>
              <Th>到</Th>
              <Th>谁设的</Th>
              <Th>说明</Th>
            </tr>
          </thead>
          <tbody>
            {m.assignments.map((a, i) => (
              <tr key={i}>
                <Td className="ui-nw">{ROLE_NAME[a.role] ?? a.role}</Td>
                <Td num align="left">
                  {a.effective_from}
                </Td>
                <Td num align="left" className="ui-nw">
                  {a.effective_to ?? "（还在生效）"}
                </Td>
                <Td className="ui-nw">{a.set_by}</Td>
                <Td className="cx-wrap" color="var(--muted)">
                  {a.note}
                </Td>
              </tr>
            ))}
            {!m.assignments.length && (
              <tr>
                <Td colSpan={5} color="var(--muted)">
                  还没有过角色
                </Td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <PanelFoot>
        <span className="ui-meta">
          股票池 {m.universe} · 输出格式 schema {m.schema_version}
          {m.model_file && (
            <>
              {" "}
              · 文件 <code className="num">{m.model_file}</code>
            </>
          )}
        </span>
        <span className="cx-inline">
          {current?.role !== "primary" && (
            <Button kind="primary" onClick={() => onAction("primary")}>
              设为主模型
            </Button>
          )}
          {!current && <Button onClick={() => onAction("shadow")}>加为影子</Button>}
          {current && <Button onClick={() => onAction("end")}>结束角色</Button>}
        </span>
      </PanelFoot>
    </Panel>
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
  const noteField = (
    <Field label="说明（可选）">
      <input value={note} onChange={(e) => setNote(e.target.value)} style={textStyle} />
    </Field>
  );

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
        <Field label="从哪天起生效">
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} style={fieldStyle} />
        </Field>
        <ul className="ui-muted">
          <li>
            {m.model_version} 从 {day(from)} 起是主模型，网站从那天起拿它的评级。
          </li>
          {primary && primary.model_version !== m.model_version && (
            <li>
              现在的主模型 {primary.model_version} 的角色在 {prev} 结束，之后没有角色（想继续跑它就再加成影子）。
            </li>
          )}
          {own && (
            <li>
              {m.model_version} 自己现在的{ROLE_NAME[own.role]}角色也在 {prev} 结束。
            </li>
          )}
        </ul>
        {noteField}
        <Field label={`手打一遍版本号 ${m.model_version} 来确认`}>
          <input value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" style={fieldStyle} />
        </Field>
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
        <Field label="从哪天起生效">
          <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} style={fieldStyle} />
        </Field>
        <p className="ui-muted">影子模型每天和主模型一起跑、一起发布，但网站默认不用它。不结束任何别的角色。</p>
        {noteField}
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
      <Field label="最后一天（含）">
        <input type="date" value={lastDay} onChange={(e) => setLastDay(e.target.value)} style={fieldStyle} />
      </Field>
      <p className="ui-muted">
        {m.model_version} 现在是{own ? ROLE_NAME[own.role] : "—"}（从 {own?.effective_from} 起），保持到 {day(lastDay)}，之后没有角色。
        {own?.role === "primary" && <strong className="c-down"> 它是主模型：结束后那个产品就没有主模型了，网站拿不到新评级。</strong>}
      </p>
    </ConfirmDialog>
  );
}
