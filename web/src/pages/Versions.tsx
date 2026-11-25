/** 版本：当前策略（/s/<策略>/versions）的版本。一个策略同一天只有一个当前版本；发布 = 从某一天起换成某个版本，
 *  原来的当前版本在前一天结束（Allen 2026-11-25：不要"模型、主模型、影子、停用"）。发布要手打一遍版本号。
 *  后台的发布只换版本，不补历史：补历史要在本机算（ql versions release），所以历史不够一年时提醒。 */
import { useState } from "react";
import { post } from "../api/client";
import { useApi } from "../api/hooks";
import type { Model, Models as M, Product, Scores } from "../api/types";
import { ConfirmDialog, fieldStyle, Load, textStyle, useToast } from "../components/console";
import { ScoreLine, VersionScores } from "../components/VersionScores";
import { PageHead, PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Chip, Panel, PanelHead, Pill, Stack } from "../design/ui";
import { day } from "../lib/format";
import { PRODUCT_NAME } from "../lib/grades";
import { useProductInfo, useProductKey } from "../lib/product";

/** 网站个股页画一年的每日评级：近一年发布过的天数少于这个就提醒（一年约 250 个评级日）。 */
const FULL_YEAR = 240;

function addDays(d: string, n: number): string {
  const t = new Date(`${d}T12:00:00Z`);
  t.setUTCDate(t.getUTCDate() + n);
  return t.toISOString().slice(0, 10);
}

const isCurrent = (m: Model) => m.role === "primary";
/** 当过当前版本的时间段（老数据里的影子段不算）。 */
const terms = (m: Model) => m.assignments.filter((a) => a.role === "primary");

export default function Versions() {
  const q = useApi<M>("/models");
  const product = useProductKey();
  const [picked, setPicked] = useState<Model>();
  return (
    <>
      <PageHead title="版本" lede="这个策略的当前版本和发布记录。发布 = 从某一天起换成这个版本" />
      <PageSection pad="bottom">
        <Load q={q} what="版本">
          {(d) => {
            const versions = d.models.filter((m) => m.product === product);
            if (!versions.length)
              return <p className="ui-meta">{PRODUCT_NAME[product] ?? product}还没有登记版本。</p>;
            return <ProductVersions product={product as Product} versions={versions} today={d.today} onRelease={setPicked} />;
          }}
        </Load>
      </PageSection>
      {picked && q.data && <ReleaseDialog m={picked} all={q.data} onClose={() => setPicked(undefined)} onDone={q.reload} />}
    </>
  );
}

/** 顶上一行"现在 · v5（11-24 起）"，下面一个版本一行：当前版本在最上面，其余按版本号从新到旧。
 *  每个版本下面是它的成绩：当前版本展开，别的折叠成一行，点"看成绩"展开。 */
function ProductVersions({ product, versions, today, onRelease }: { product: Product; versions: Model[]; today: string; onRelease: (m: Model) => void }) {
  const scores = useApi<Scores>(`/scores?product=${encodeURIComponent(product)}`);
  const info = useProductInfo();
  const [open, setOpen] = useState<Set<string>>(new Set());
  const toggle = (v: string) => setOpen((s) => new Set(s.has(v) ? [...s].filter((x) => x !== v) : [...s, v]));
  const current = versions.find(isCurrent);
  const since = current && terms(current).at(-1)?.effective_from;
  const first = versions.flatMap((m) => m.assignments.map((a) => a.effective_from)).sort()[0] ?? today;
  const sorted = [...versions].sort((a, b) => Number(isCurrent(b)) - Number(isCurrent(a)) || b.model_version.localeCompare(a.model_version, undefined, { numeric: true }));
  return (
    <Panel flush>
      <PanelHead title={PRODUCT_NAME[product]}>
        <span className="cx-meta">
          <span>
            现在 · <b>{current?.model_version ?? "—"}</b>
            {since && `（${since.slice(5)} 起）`}
          </span>
          <span>一共 {versions.length} 个版本</span>
        </span>
      </PanelHead>
      {sorted.map((m) => {
        const shown = isCurrent(m) || open.has(m.model_version);
        return (
          <div key={m.model_version}>
            <VersionRow m={m} first={first} today={today} onRelease={() => onRelease(m)} />
            <div className="cx-scores">
              <div className="cx-inline">
                <span className="ui-meta">
                  成绩 · <ScoreLine b={scores.data?.by_version[m.model_version]} />
                </span>
                {!isCurrent(m) && <Chip onClick={() => toggle(m.model_version)}>{shown ? "收起" : "看成绩"}</Chip>}
              </div>
              {shown && <VersionScores version={m.model_version} info={info} />}
            </div>
          </div>
        );
      })}
    </Panel>
  );
}

/** 一个版本一行：版本号、说明、状态 | 什么时候是当前版本（时间线和每一段） | 发布。 */
function VersionRow({ m, first, today, onRelease }: { m: Model; first: string; today: string; onRelease: () => void }) {
  const t0 = Date.parse(`${first}T00:00:00Z`);
  const t1 = Date.parse(`${addDays(today, 1)}T00:00:00Z`);
  const at = (d: string) => Math.max(0, Math.min(100, ((Date.parse(`${d}T00:00:00Z`) - t0) / (t1 - t0)) * 100));
  const upcoming = m.upcoming.filter((u) => u.role === "primary");
  const past = terms(m).filter((a) => a.effective_from <= today);
  return (
    <div className="cx-model">
      <Stack
        primary={
          <span className="cx-inline">
            <b className="num">{m.model_version}</b>
            {isCurrent(m) ? <Pill tone="up">当前版本</Pill> : past.length ? <Pill>历史版本</Pill> : !upcoming.length && <Pill tone="muted">没当过当前版本</Pill>}
            {upcoming.map((u) => (
              <Pill key={u.effective_from} tone="warn">
                {u.effective_from.slice(5)} 起是当前版本
              </Pill>
            ))}
          </span>
        }
        secondary={
          <>
            {m.description || "（没有说明）"}
            <span className="cx-meta">
              <span>近一年发布过 {m.history_days} 天</span>
            </span>
          </>
        }
      />
      <div>
        <div className="cx-track" title="绿 = 当前版本；灰 = 2026-11-25 以前的影子">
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
          {terms(m).map((a, i) => (
            <span key={i} title={a.note}>
              {a.effective_from > today ? `${a.effective_from.slice(5)} 起` : `${a.effective_from.slice(5)}–${a.effective_to ? a.effective_to.slice(5) : "今天"}`} <b>当前版本</b>
            </span>
          ))}
          {!terms(m).length && <span>还没当过当前版本</span>}
        </p>
      </div>
      <span className="cx-inline">{!isCurrent(m) && !upcoming.length && <Chip onClick={onRelease}>发布为当前版本</Chip>}</span>
    </div>
  );
}

function ReleaseDialog({ m, all, onClose, onDone }: { m: Model; all: M; onClose: () => void; onDone: () => void }) {
  const toast = useToast();
  const [from, setFrom] = useState(addDays(all.today, 1));
  const [note, setNote] = useState("");
  const [confirm, setConfirm] = useState("");
  const current = all.models.find((x) => x.product === m.product && isCurrent(x));
  const short = m.history_days < FULL_YEAR;
  return (
    <ConfirmDialog
      title={`发布 ${m.model_version} 为${PRODUCT_NAME[m.product]}的当前版本`}
      confirm="发布"
      danger
      ready={confirm.trim() === m.model_version && !!from}
      onClose={onClose}
      onConfirm={async () => {
        await post(`/models/${encodeURIComponent(m.model_version)}/release`, { effective_from: from, note, confirm: confirm.trim() });
        toast(`${m.model_version} 从 ${from} 起是当前版本`);
        onDone();
      }}
    >
      <Field label="从哪个评级日起">
        <input type="date" value={from} onChange={(e) => setFrom(e.target.value)} style={fieldStyle} />
      </Field>
      <ul className="ui-muted">
        <li>
          {m.model_version} 从 {day(from)} 起是当前版本，网站从那天起显示它的评级。
        </li>
        {current && (
          <li>
            现在的 {current.model_version} 到 {addDays(from, -1)} 为止，之后是历史版本。
          </li>
        )}
        {short && (
          <li>
            <strong className="c-down">
              {m.model_version} 近一年只发布过 {m.history_days} 天：网站个股页的一年走势会从这次发布重新开始。
            </strong>{" "}
            要先补历史，在本机跑 <code className="num">ql versions release {m.model_version} --from {from}</code>（补完历史再换版本），不在这里点。
          </li>
        )}
      </ul>
      <Field label="说明（可选）">
        <input value={note} onChange={(e) => setNote(e.target.value)} style={textStyle} />
      </Field>
      <Field label={`手打一遍版本号 ${m.model_version} 来确认`}>
        <input value={confirm} onChange={(e) => setConfirm(e.target.value)} autoComplete="off" style={fieldStyle} />
      </Field>
    </ConfirmDialog>
  );
}
