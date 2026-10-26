import { type FormEvent, useEffect, useRef, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { active, api, type BacktestIn, type BacktestOptions, type Job, type StrategyBrief, type StudyParams } from "@/api";
import { Code, PageHead, Waiting } from "@/components/page";
import { Facts, KpiCell, KpiStrip, Panel, PanelFoot, PanelHead, Pill, type PillTone, Segmented, Td, Th } from "@/design/ui";
import { duration, when } from "@/lib/format";
import { useApi } from "@/lib/use-api";
import { usePoll } from "@/lib/use-poll";

// Each choice: [short label, what it means].
const COSTS: Record<string, [string, string]> = {
  size: ["按市值扣", "P5 的成本表：每笔交易按公司市值扣半个价差加佣金和冲击"],
  none: ["不扣", "毛收益：看信号本身，不能当成能拿到的收益"],
};
const ENGINES: Record<string, [string, string]> = {
  loop: ["loop", "参照实现，一天一天走"],
  fast: ["fast", "numpy 版，和 loop 结果相同（有测试对照）"],
};
const STATUS: Record<Job["status"], [string, PillTone]> = {
  queued: ["排队", "muted"],
  running: ["在跑", "accent"],
  done: ["完成", "up"],
  failed: ["失败", "down"],
};

export function StatusPill({ job }: { job: { status: Job["status"] } }) {
  const [label, t] = STATUS[job.status];
  return <Pill tone={t}>{label}</Pill>;
}

/** 发起回测: the arguments of `python -m qf backtest`, then POST /api/backtests. */
export function NewBacktest() {
  const [params] = useSearchParams();
  const { data, error } = useApi(() => Promise.all([api.strategies(), api.backtestOptions()]));
  if (!data) return <Waiting title="发起回测" error={error} />;
  const [strategies, options] = data;
  return <LaunchForm strategies={strategies} options={options} initial={params.get("strategy") ?? strategies[0]?.name ?? ""} />;
}

function LaunchForm({ strategies, options, initial }: { strategies: StrategyBrief[]; options: BacktestOptions; initial: string }) {
  const [b, setB] = useState<BacktestIn>({ strategy: initial, start: "2023-01-01", end: options.sessions.last, fill: null, costs: "size", engine: "loop", label: "" });
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string>();
  const go = useNavigate();
  const set = (k: keyof BacktestIn) => (v: string | null) => setB((x) => ({ ...x, [k]: v }));
  const s = strategies.find((x) => x.name === b.strategy);
  // Start from the period of the strategy's last backtest: a rerun of the same version is not a new trial.
  const { data: detail } = useApi(() => api.strategy(b.strategy), [b.strategy]);
  const last = detail?.run_list[0];
  useEffect(() => {
    if (last) setB((x) => ({ ...x, start: last.start, end: last.end }));
  }, [last]);

  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSending(true);
    setError(undefined);
    api.startBacktest(b).then(
      (j) => go(`/jobs/${j.id}`),
      (err: Error) => {
        setError(err.message);
        setSending(false);
      },
    );
  };

  return (
    <>
      <PageHead title="发起回测" back={{ to: "/backtests", label: "回测" }} sub="和 python -m qf backtest 一样的参数、一样的结果：写进 runs/，登记进 registry/" />
      <div className="lab-cols">
        <form onSubmit={submit}>
          <Panel flush>
            <PanelHead title="设置" />
            <div className="lab-form">
              <label htmlFor="bt-strategy">策略</label>
              <div>
                <select id="bt-strategy" className="lab-select num" value={b.strategy} onChange={(e) => set("strategy")(e.target.value)}>
                  {strategies.map((x) => (
                    <option key={x.name}>{x.name}</option>
                  ))}
                </select>
                {s && <p className="ui-meta">{s.summary}</p>}
              </div>

              <label htmlFor="bt-start">区间</label>
              <div>
                <div className="lab-form-row">
                  <input id="bt-start" type="date" className="lab-input num" required min={options.sessions.first} max={options.sessions.last} value={b.start} onChange={(e) => set("start")(e.target.value)} />
                  <span className="c-muted">→</span>
                  <input type="date" aria-label="结束" className="lab-input num" required min={options.sessions.first} max={options.sessions.last} value={b.end} onChange={(e) => set("end")(e.target.value)} />
                </div>
                <p className="ui-meta">
                  数据 <span className="num">{options.sessions.first} → {options.sessions.last}</span>
                  {last && <>；默认是这个策略上一次回测的区间</>}
                </p>
              </div>

              <label htmlFor="bt-fill">成交</label>
              <select id="bt-fill" className="lab-select num" value={b.fill ?? ""} onChange={(e) => set("fill")(e.target.value || null)}>
                <option value="">策略默认（{s?.fill ?? "—"}）</option>
                {options.fills.map((f) => (
                  <option key={f}>{f}</option>
                ))}
              </select>

              <span>成本</span>
              <div>
                <Segmented options={options.costs.map((k) => ({ key: k, label: COSTS[k]?.[0] ?? k }))} value={b.costs} onChange={set("costs")} />
                <p className="ui-meta">{COSTS[b.costs]?.[1]}</p>
              </div>

              <span>引擎</span>
              <div>
                <Segmented mono options={options.engines.map((k) => ({ key: k, label: ENGINES[k]?.[0] ?? k }))} value={b.engine} onChange={set("engine")} />
                <p className="ui-meta">{ENGINES[b.engine]?.[1]}</p>
              </div>

              <label htmlFor="bt-label">备注</label>
              <input id="bt-label" className="lab-input lab-wide" placeholder="写进实验登记，比如：不扣成本看看" value={b.label} onChange={(e) => set("label")(e.target.value)} />
            </div>
            {error && <p className="lab-error c-down">{error}</p>}
            <PanelFoot>
              <span className="ui-meta">一次只跑一个，后发起的排队</span>
              <button type="submit" className="lab-button" disabled={sending || !b.strategy}>
                {sending ? "发起中…" : "发起回测"}
              </button>
            </PanelFoot>
          </Panel>
        </form>
        <Panel>
          <PanelHead title="会登记成一次尝试吗" />
          <div className="lab-prose">
            <p>每次回测都写进实验登记（registry/）。策略的代码、参数、成交、成本、区间合起来是一个"版本"。</p>
            <p>同一个版本重跑（比如数据更新以后）不算新的尝试；改了其中任何一样，就多一个版本。报告里的 Deflated Sharpe 按版本数打折：试得越多，同样的夏普越不可信。</p>
            <p>所以区间默认用这个策略上一次的区间。想试新的区间可以改，只是要知道它算一次尝试。</p>
          </div>
        </Panel>
      </div>
    </>
  );
}

/** 任务: one job, asked about every second; a backtest that finishes while
 *  the page is open goes straight to its results. */
export function JobPage() {
  const { id = "" } = useParams();
  const go = useNavigate();
  const { data: j, error } = usePoll(() => api.job(id), 1000, active, [id]);
  const was = useRef<Job["status"] | undefined>(undefined);
  useEffect(() => {
    if (!j) return;
    // A factor study is shown on its factor's page.
    if (j.kind === "study") return void go(`/factors/${(j.params as unknown as StudyParams).factor}?job=${j.id}`, { replace: true });
    if (j.status === "done" && was.current && was.current !== "done" && j.result) go(`/backtests/${j.result.run}`, { replace: true });
    was.current = j.status;
  }, [j, go]);
  if (!j) return <Waiting title="任务" error={error} what="任务" />;
  const p = j.params;
  return (
    <>
      <PageHead
        title={
          <>
            回测 <Link to={`/strategies/${p.strategy}`} className="num">{p.strategy}</Link> <StatusPill job={j} />
          </>
        }
        back={{ to: "/backtests", label: "回测" }}
        sub={
          <>
            任务 <span className="num">{j.id}</span> · 发起于 <span className="num">{when(j.created)}</span>
          </>
        }
      />
      <Panel flush>
        <KpiStrip columns={4}>
          <KpiCell label="状态" value={STATUS[j.status][0]} tone={j.status === "failed" ? "down" : j.status === "done" ? "up" : undefined} />
          <KpiCell label="用时" value={duration(j.seconds)} sub={j.status === "running" ? "回测加分析，通常一分钟以内" : undefined} />
          <KpiCell label="前面还有" value={j.status === "queued" ? `${j.ahead} 个` : "—"} />
          <KpiCell label="这个策略的版本数" value={j.result ? j.result.versions : "—"} sub={j.result ? `登记过 ${j.result.runs} 次回测` : undefined} />
        </KpiStrip>
      </Panel>

      {j.status === "done" && j.result && (
        <Panel>
          <p>
            跑完了：
            <Link className="c-accent num" to={`/backtests/${j.result.run}`}>
              runs/{j.result.run}
            </Link>
            ，版本 <span className="num">{j.result.version}</span>
          </p>
        </Panel>
      )}
      {j.status === "failed" && j.error && (
        <Panel flush>
          <PanelHead title="出错了" note="Python 的报错原文；什么也没有写进 runs/" />
          <Code>{j.error}</Code>
        </Panel>
      )}

      <Panel flush>
        <PanelHead title="命令行" note="在终端跑这一条，结果一样" />
        <Code>{j.command}</Code>
      </Panel>
      <Panel>
        <PanelHead title="参数" />
        <Facts
          rows={[
            { label: "区间", value: `${p.start} → ${p.end}` },
            { label: "成交", value: p.fill ?? "策略默认" },
            { label: "成本", value: COSTS[p.costs]?.[0] ?? p.costs, num: false },
            { label: "引擎", value: p.engine },
            { label: "备注", value: p.label || "—", num: false },
          ]}
        />
      </Panel>
    </>
  );
}

/** The jobs the pages started since `qf web` did; `onFinish` when one finishes. */
export function JobsPanel({ onFinish }: { onFinish: () => void }) {
  const { data } = usePoll(api.jobs, 1500, (js) => js.some(active));
  const running = useRef(0);
  useEffect(() => {
    const n = data?.filter(active).length ?? 0;
    if (n < running.current) onFinish();
    running.current = n;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [data]);
  const shown = data?.filter((j) => j.kind === "backtest");
  if (!shown?.length) return null;
  return (
    <Panel flush>
      <PanelHead title="网页发起的回测" note="qf web 重启后这张表清空；结果留在 runs/" />
      <table>
        <thead>
          <tr>
            <Th>任务</Th>
            <Th>策略</Th>
            <Th>区间</Th>
            <Th>状态</Th>
            <Th align="right">用时</Th>
            <Th>结果</Th>
          </tr>
        </thead>
        <tbody>
          {shown.map((j) => (
            <tr key={j.id}>
              <Td num align="left">
                <Link className="c-accent" to={`/jobs/${j.id}`}>
                  {j.id}
                </Link>
              </Td>
              <Td num align="left">{j.params.strategy}</Td>
              <Td num align="left">
                {j.params.start} → {j.params.end}
              </Td>
              <Td>
                <StatusPill job={j} />
              </Td>
              <Td num>{duration(j.seconds)}</Td>
              <Td num align="left">
                {j.result ? (
                  <Link className="c-accent" to={`/backtests/${j.result.run}`}>
                    {j.result.run}
                  </Link>
                ) : (
                  "—"
                )}
              </Td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}
