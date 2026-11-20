/** 任务：运行记录，可筛选；"重跑今天""补跑某一天"启动每日任务，然后跟着它的状态直到结束。 */
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { post, qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Job, Launched, Run, Runs as R } from "../api/types";
import { Button, ConfirmDialog, DataTable, ErrorBox, fieldStyle, Load, RunStatus, textStyle, useToast } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Chip, Panel, PanelHead } from "../design/ui";
import { duration, time } from "../lib/format";
import { PRODUCT_NAME, ROLE_NAME } from "../lib/grades";

const STATUSES = ["", "running", "succeeded", "failed", "conflict", "duplicate", "closed"];

export default function Runs() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const f = Object.fromEntries(params.entries());
  const product = f.product ?? "grades";
  const q = useApi<R>(`/runs${qs({ product, status: f.status, model: f.model, from: f.from, to: f.to, before: f.before, limit: 100 })}`, { refresh: 30 });
  const [dialog, setDialog] = useState<"today" | "day">();
  const [job, setJob] = useState<Launched>();
  const set = (k: string, v: string) => {
    const next = { ...f, [k]: v };
    delete next.before;
    if (k === "product") delete next.model;
    nav(`/runs${qs(next)}`);
  };
  return (
    <>
      <PageHead
        title="任务"
        lede="每一次运行都有记录：数据更新、算因子、每个模型每天的评级"
        action={
          <span className="cx-inline">
            <Button kind="primary" onClick={() => setDialog("today")}>
              重跑今天
            </Button>
            <Button onClick={() => setDialog("day")}>补跑某一天</Button>
          </span>
        }
      />
      <PageSection pad="bottom">
        <div className="cx-stack">
          {job && <JobWatch job={job} onDone={q.reload} onClose={() => setJob(undefined)} />}
          <div className="cx-toolbar">
            <Field label="产品">
              <select value={product} onChange={(e) => set("product", e.target.value)} style={textStyle}>
                {["grades", "grades_short", "data", "features"].map((p) => (
                  <option key={p} value={p}>
                    {PRODUCT_NAME[p]}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="状态">
              <select value={f.status ?? ""} onChange={(e) => set("status", e.target.value)} style={fieldStyle}>
                {STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {s || "全部"}
                  </option>
                ))}
              </select>
            </Field>
            <Field label="模型">
              <select value={f.model ?? ""} onChange={(e) => set("model", e.target.value)} style={fieldStyle}>
                <option value="">全部</option>
                {(q.data?.models ?? []).map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </select>
            </Field>
            <Field label="从">
              <input type="date" value={f.from ?? ""} onChange={(e) => set("from", e.target.value)} style={fieldStyle} />
            </Field>
            <Field label="到">
              <input type="date" value={f.to ?? ""} onChange={(e) => set("to", e.target.value)} style={fieldStyle} />
            </Field>
            {Object.keys(f).length > 0 && <Chip onClick={() => nav("/runs")}>清除筛选</Chip>}
          </div>
          <Load q={q} what="运行记录">
            {(d) => (
              <DataTable<Run>
                rows={d.runs}
                rowKey={(r) => r.run_id}
                onRowClick={(r) => nav(`/runs/${r.run_id}`)}
                empty="没有符合条件的运行记录。"
                cols={[
                  { key: "started_at", title: "开始（美东）", render: (r) => <span className="num">{time(r.started_at)}</span> },
                  { key: "product", title: "产品", render: (r) => PRODUCT_NAME[r.product] ?? r.product },
                  { key: "as_of", title: "日期", render: (r) => <span className="num">{r.as_of}</span> },
                  { key: "model_version", title: "模型", render: (r) => <span className="num">{r.model_version}</span> },
                  { key: "role", title: "角色", render: (r) => ROLE_NAME[r.role] ?? r.role },
                  { key: "status", title: "状态", render: (r) => <RunStatus status={r.status} errorKind={r.error_kind} published={r.published_seq !== null} /> },
                  { key: "error", title: "失败原因", render: (r) => r.error ?? "", sort: false, wrap: true, color: "var(--muted)" },
                  { key: "attempt", title: "第几次", num: true },
                  {
                    key: "dur",
                    title: "用时",
                    num: true,
                    render: (r) => duration(r.started_at, r.finished_at),
                    sort: (r) => (r.finished_at ? new Date(r.finished_at).getTime() - new Date(r.started_at).getTime() : null),
                  },
                  { key: "code_version", title: "代码", render: (r) => <span className="num">{r.code_version ?? (r.backtest_id ? `QC ${r.backtest_id.slice(0, 8)}` : "—")}</span> },
                  { key: "data_version", title: "数据版本", render: (r) => <span className="num">{r.data_version ?? "—"}</span>, color: "var(--muted)" },
                ]}
                foot={
                  d.next_before && (
                    <Link to={`/runs${qs({ ...f, before: d.next_before })}`} className="c-accent-ink">
                      更早的 →
                    </Link>
                  )
                }
              />
            )}
          </Load>
        </div>
      </PageSection>
      {dialog && <LaunchDialog kind={dialog} onClose={() => setDialog(undefined)} onLaunched={setJob} />}
    </>
  );
}

function LaunchDialog({ kind, onClose, onLaunched }: { kind: "today" | "day"; onClose: () => void; onLaunched: (j: Launched) => void }) {
  const toast = useToast();
  const [asOf, setAsOf] = useState("");
  const [models, setModels] = useState("");
  const [test, setTest] = useState(false);
  const [force, setForce] = useState(kind === "today");
  const [product, setProduct] = useState("grades");
  return (
    <ConfirmDialog
      title={kind === "today" ? "重跑今天的每日任务" : "补跑某一天"}
      confirm="启动"
      ready={kind === "today" || !!asOf}
      onClose={onClose}
      onConfirm={async () => {
        const body = {
          as_of: kind === "day" ? asOf : undefined,
          product,
          models: models.split(",").map((m) => m.trim()).filter(Boolean),
          test,
          force,
        };
        const j = await post<Launched>("/runs/daily", body);
        toast(`已启动：${j.execution}`);
        onLaunched(j);
      }}
    >
      <p className="ui-muted">
        {kind === "today"
          ? "按“今天该评哪一天”跑一遍：更新数据 → 算因子 → 每个有角色的模型评级、发布。已经发布过的，内容相同记“重复”，不同记“冲突”，都不会改掉已发布的。"
          : "给指定的一天跑一遍。已经发布的评级不会被改：相同记“重复”，不同记“冲突”。"}
      </p>
      {kind === "day" && (
        <Field label="哪一天">
          <input type="date" value={asOf} onChange={(e) => setAsOf(e.target.value)} style={fieldStyle} />
        </Field>
      )}
      <Field label="产品">
        <select value={product} onChange={(e) => setProduct(e.target.value)} style={textStyle}>
          <option value="grades">长期评级</option>
          <option value="grades_short">短期评级</option>
        </select>
      </Field>
      <Field label="只跑这些模型（可选，逗号分开）">
        <input value={models} onChange={(e) => setModels(e.target.value)} placeholder="例如 v5,v4" style={fieldStyle} />
      </Field>
      <div className="chip-row">
        <Chip pressed={test} onClick={() => setTest((v) => !v)}>
          测试模式（版本号加 -test）
        </Chip>
        <Chip pressed={force} onClick={() => setForce((v) => !v)}>
          已发布的也再算一遍（force）
        </Chip>
      </div>
    </ConfirmDialog>
  );
}

/** 启动之后跟着任务的状态，每 3 秒问一次，直到结束。 */
export function JobWatch({ job, onDone, onClose }: { job: Launched; onDone?: () => void; onClose: () => void }) {
  const [finished, setFinished] = useState(false);
  const q = useApi<Job>(`/jobs/${encodeURIComponent(job.execution)}`, { refresh: finished ? 0 : 3 });
  const status = q.data?.status;
  useEffect(() => {
    if (status === "succeeded" || status === "failed") {
      setFinished(true);
      onDone?.();
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [status]);
  if (q.error) return <ErrorBox error={q.error} />;
  return (
    <Panel flush>
      <PanelHead title={<span className="num">任务 {job.execution}</span>} note={<>参数：<code className="num">{job.args.join(" ") || "（默认）"}</code></>}>
        {status ? <RunStatus status={status} /> : null}
        <Chip onClick={onClose}>关掉</Chip>
      </PanelHead>
    </Panel>
  );
}
