/** 模型：当前策略（/s/<策略>/models）的模型，每个模型的说明、当前角色和角色的历史。操作都要确认；设为主模型要手打一遍版本号。 */
import { useState } from "react";
import { post } from "../api/client";
import { useApi } from "../api/hooks";
import type { Model, Models as M, Product } from "../api/types";
import { ConfirmDialog, fieldStyle, Load, textStyle, useToast } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Chip, Panel, PanelHead, Pill, Stack } from "../design/ui";
import { day } from "../lib/format";
import { PRODUCT_NAME, ROLE_NAME } from "../lib/grades";
import { useProductKey } from "../lib/product";

type Action = { kind: "primary" | "shadow" | "end"; model: Model };

function addDays(d: string, n: number): string {
  const t = new Date(`${d}T12:00:00Z`);
  t.setUTCDate(t.getUTCDate() + n);
  return t.toISOString().slice(0, 10);
}

const open = (m: Model) => m.assignments.find((a) => a.effective_to === null);

export default function Models() {
  const q = useApi<M>("/models");
  const product = useProductKey();
  const [action, setAction] = useState<Action>();
  return (
    <>
      <PageHead title="模型" lede="这个策略的主模型、影子和换模型的历史" />
      <PageSection pad="bottom">
        <Load q={q} what="模型">
          {(d) => (
            <div className="cx-stack">
              {([product] as Product[]).map((p) => {
                const models = d.models.filter((m) => m.product === p);
                if (!models.length)
                  return (
                    <p key={p} className="ui-meta">
                      {PRODUCT_NAME[p] ?? p}还没有登记模型。
                    </p>
                  );
                return <ProductModels key={p} product={p} models={models} today={d.today} onAction={(kind, m) => setAction({ kind, model: m })} />;
              })}
            </div>
          )}
        </Load>
      </PageSection>
      {action && q.data && <ActionDialog action={action} all={q.data} onClose={() => setAction(undefined)} onDone={q.reload} />}
    </>
  );
}

/** 一个产品：顶上一行"现在 · 主模型 v5（11-20 起）· 影子 v4"，下面一个模型一行。 */
function ProductModels({ product, models, today, onAction }: { product: Product; models: Model[]; today: string; onAction: (k: Action["kind"], m: Model) => void }) {
  const primary = models.find((m) => m.role === "primary");
  const shadows = models.filter((m) => m.role === "shadow");
  const since = (m: Model) => [...m.assignments].reverse().find((a) => a.effective_from <= today && (a.effective_to === null || a.effective_to >= today))?.effective_from;
  const first = models.flatMap((m) => m.assignments.map((a) => a.effective_from)).sort()[0] ?? today;
  const order = (m: Model) => (m.role === "primary" ? 0 : m.role === "shadow" ? 1 : 2);
  const sorted = [...models].sort((a, b) => order(a) - order(b) || b.model_version.localeCompare(a.model_version));
  return (
    <Panel flush>
      <PanelHead title={PRODUCT_NAME[product]}>
        <span className="cx-meta">
          <span>
            现在 · 主模型 <b>{primary?.model_version ?? "—"}</b>
            {primary && `（${since(primary)?.slice(5)} 起）`}
          </span>
          <span>
            影子 <b>{shadows.map((m) => m.model_version).join("、") || "—"}</b>
          </span>
        </span>
      </PanelHead>
      {sorted.map((m) => (
        <ModelRow key={m.model_version} m={m} first={first} today={today} onAction={(k) => onAction(k, m)} />
      ))}
    </Panel>
  );
}

/** 一个模型一行：版本、说明、今天的角色 | 角色时间线（从最早的角色到今天）和变更记录 | 操作。 */
function ModelRow({ m, first, today, onAction }: { m: Model; first: string; today: string; onAction: (k: Action["kind"]) => void }) {
  const current = open(m);
  const t0 = Date.parse(`${first}T00:00:00Z`);
  const t1 = Date.parse(`${addDays(today, 1)}T00:00:00Z`);
  const at = (d: string) => Math.max(0, Math.min(100, ((Date.parse(`${d}T00:00:00Z`) - t0) / (t1 - t0)) * 100));
  return (
    <div className="cx-model">
      <Stack
        primary={
          <span className="cx-inline">
            <b className="num">{m.model_version}</b>
            {m.role ? <Pill tone={m.role === "primary" ? "up" : "accent"}>{ROLE_NAME[m.role] ?? m.role}</Pill> : <Pill>已停用</Pill>}
            {m.upcoming.map((u) => (
              <Pill key={u.effective_from} tone="warn">
                {u.effective_from.slice(5)} 起{ROLE_NAME[u.role] ?? u.role}
              </Pill>
            ))}
          </span>
        }
        secondary={m.description || "（没有说明）"}
      />
      <div>
        <div className="cx-track" title="角色时间线：绿 = 主模型，蓝 = 影子">
          {m.assignments.map((a, i) => {
            const left = at(a.effective_from);
            const right = at(a.effective_to ? addDays(a.effective_to, 1) : addDays(today, 1));
            return <span key={i} className={`cx-role-${a.role}`} style={{ left: `${left}%`, width: `${Math.max(0.5, right - left)}%` }} />;
          })}
        </div>
        <div className="cx-axis">
          <span>{first}</span>
          <span>{today}</span>
        </div>
        <p className="cx-meta">
          {m.assignments.map((a, i) => (
            <span key={i} title={a.note}>
              {a.effective_from.slice(5)}–{a.effective_to ? a.effective_to.slice(5) : "今天"} <b>{ROLE_NAME[a.role] ?? a.role}</b>
            </span>
          ))}
          {!m.assignments.length && <span>还没有过角色</span>}
        </p>
      </div>
      <span className="cx-inline">
        {current?.role !== "primary" && <Chip onClick={() => onAction("primary")}>设为主模型</Chip>}
        {!current && <Chip onClick={() => onAction("shadow")}>加为影子</Chip>}
        {current && <Chip onClick={() => onAction("end")}>结束角色</Chip>}
      </span>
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
