import { type FormEvent, useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { active, api, type Factor, type FactorBrief, SIZES, type Size, type StudyEntry, type StudyIn, type StudyResult } from "@/api";
import { Code, PageHead, Waiting } from "@/components/page";
import { Bars } from "@/components/bar-chart";
import { SeriesChart } from "@/components/series-chart";
import { Empty, KpiCell, KpiStrip, Panel, PanelFoot, PanelHead, Pill, Segmented, Td, Th } from "@/design/ui";
import { duration, fixed, pct, tone, when } from "@/lib/format";
import { useApi } from "@/lib/use-api";
import { usePoll } from "@/lib/use-poll";
import { StatusPill } from "@/pages/launch";

const SIZE_LABEL: Record<Size, string> = { all: "全部", large: "大盘（前 500）", mid: "中盘（501–1500）", small: "小盘（1501–3000）" };
const UNIVERSES = [
  { key: "qf", label: "qf" },
  { key: "p6", label: "p6（复现 P10）" },
] as const;

/** "+0.023 (t 3.1)" from a registry entry's result for one size. */
function icT(e: StudyEntry | null, size: Size) {
  const r = e?.results[size];
  if (!r) return "—";
  return (
    <>
      <span className={tone(r.IC)}>{fixed(r.IC, 3, true)}</span> <span className="c-muted">t {fixed(r["NW t"], 1, true)}</span>
    </>
  );
}

/** 因子研究: SUE and P8's 18 factors, with what the registry remembers of each. */
export function Factors() {
  const { data, error } = useApi(api.factors);
  if (!data) return <Waiting title="因子研究" error={error} />;
  const groups = [...new Set(data.map((f) => f.group))];
  return (
    <>
      <PageHead title="因子研究" sub="每个因子能不能预测下个月的收益：每个月在行业内把因子和下月收益各排一次序，算相关（Rank IC，P8 / P10 的方法）。IC 为负 = 越低越好" />
      <Panel flush>
        <table>
          <thead>
            <tr>
              <Th>因子</Th>
              <Th>怎么算</Th>
              <Th align="right">研究过</Th>
              <Th>最近一次</Th>
              <Th align="right">IC 全部</Th>
              <Th align="right">IC 大盘</Th>
            </tr>
          </thead>
          {groups.map((g) => (
            <tbody key={g}>
              <tr>
                <Td colSpan={6} className="lab-group">
                  {g}
                </Td>
              </tr>
              {data.filter((f) => f.group === g).map((f) => (
                <FactorRow key={f.name} f={f} />
              ))}
            </tbody>
          ))}
        </table>
        <PanelFoot>
          <span className="ui-meta">"最近一次"来自实验登记（registry/）：每次研究都登记，登记里只留各规模的 IC 和 t；图要点进去再跑一次（几秒）。大盘 = 每月市值前 500 名；10/28 之前的研究按 100 亿以上登记，这一列显示为 —。</span>
        </PanelFoot>
      </Panel>
    </>
  );
}

function FactorRow({ f }: { f: FactorBrief }) {
  const c = f.last?.config;
  return (
    <tr>
      <Td>
        <Link className="c-accent" to={`/factors/${f.name}`}>
          {f.label}
        </Link>{" "}
        <span className="num c-muted2">{f.name}</span>
      </Td>
      <Td className="c-muted">{f.what}</Td>
      <Td num>{f.studies ? `${f.studies} 次` : "—"}</Td>
      <Td num align="left">
        {c ? `${String(c.start)} → ${String(c.end)} · ${String(c.universe)}` : "—"}
      </Td>
      <Td num>{icT(f.last, "all")}</Td>
      <Td num>{icT(f.last, "large")}</Td>
    </tr>
  );
}

/** One factor: run a study (POST /api/factors/{name}/study), see it, and the
 *  studies the registry remembers. */
export function FactorPage() {
  const { name = "" } = useParams();
  const [params, setParams] = useSearchParams();
  const jobId = params.get("job");
  const [seen, setSeen] = useState(0);
  const { data, error } = useApi(() => Promise.all([api.factor(name), api.backtestOptions()]), [name]);
  if (!data) return <Waiting title="因子研究" error={error} />;
  const [f, options] = data;
  return (
    <>
      <PageHead
        title={
          <>
            {f.label} <span className="num c-muted2">{f.name}</span>
          </>
        }
        back={{ to: "/factors", label: "因子研究" }}
        sub={f.what}
      />
      <StudyForm f={f} last={options.sessions.last} first={options.sessions.first} onStart={(id) => setParams({ job: id })} />
      {jobId && <StudyJob id={jobId} onDone={() => setSeen((n) => n + 1)} />}
      <History name={name} first={f} seen={seen} />
    </>
  );
}

function StudyForm({ f, first, last, onStart }: { f: Factor; first: string; last: string; onStart: (job: string) => void }) {
  const prev = f.history[0]?.config;
  const [b, setB] = useState<StudyIn>({ start: prev?.start ?? "2021-01-01", end: prev?.end ?? last, universe: prev?.universe ?? "qf" });
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string>();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setSending(true);
    setError(undefined);
    api.startStudy(f.name, b).then(
      (j) => {
        setSending(false);
        onStart(j.id);
      },
      (err: Error) => {
        setError(err.message);
        setSending(false);
      },
    );
  };
  return (
    <form onSubmit={submit}>
      <Panel flush>
        <PanelHead title="跑一次研究" note={prev ? "默认用上一次的设置：同一个版本重跑不算新的尝试" : "每次研究都登记进 registry/"} />
        <div className="lab-form">
          <label htmlFor="st-start">区间</label>
          <div>
            <div className="lab-form-row">
              <input id="st-start" type="date" className="lab-input num" required min={first} max={last} value={b.start} onChange={(e) => setB({ ...b, start: e.target.value })} />
              <span className="c-muted">→</span>
              <input type="date" aria-label="结束" className="lab-input num" required min={first} max={last} value={b.end} onChange={(e) => setB({ ...b, end: e.target.value })} />
            </div>
            <p className="ui-meta">每个月底的分数 vs 下个月的收益；P10 用的是 2021-01 → 2026-08</p>
          </div>
          <span>口径</span>
          <div>
            <Segmented options={UNIVERSES} value={b.universe} onChange={(v) => setB({ ...b, universe: v })} />
            <p className="ui-meta">{b.universe === "qf" ? "qf 自己的股票池和下月收益（去掉了判定为错的市值）" : "P6 的 eligible 和 ret_next，只为了和 P8–P12 的数字对上"}</p>
          </div>
        </div>
        {error && <p className="lab-error c-down">{error}</p>}
        <PanelFoot>
          <span className="ui-meta">全部 / 大盘 / 中盘 / 小盘一起算，跑完在下面切换</span>
          <button type="submit" className="lab-button" disabled={sending}>
            {sending ? "发起中…" : "跑研究"}
          </button>
        </PanelFoot>
      </Panel>
    </form>
  );
}

function StudyJob({ id, onDone }: { id: string; onDone: () => void }) {
  const { data: j, error } = usePoll(() => api.study(id), 1000, active, [id]);
  const done = j?.status === "done";
  useEffect(() => {
    if (done) onDone();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [done]);
  if (error) return <Panel><p className="c-down">{error}</p></Panel>;
  if (!j) return null;
  if (j.status === "failed")
    return (
      <Panel flush>
        <PanelHead title="出错了" note={j.command} />
        <Code>{j.error ?? ""}</Code>
      </Panel>
    );
  if (!j.result)
    return (
      <Panel>
        <p>
          <StatusPill job={j} /> <span className="num">{j.command}</span> · {j.status === "queued" ? `前面还有 ${j.ahead} 个任务` : duration(j.seconds)}
        </p>
      </Panel>
    );
  return <StudyResults r={j.result} command={j.command} started={j.created} seconds={j.seconds} />;
}

function StudyResults({ r, command, started, seconds }: { r: StudyResult; command: string; started: string; seconds: number | null }) {
  const [size, setSize] = useState<Size>("large");
  const v = r.universes[size];
  const row = r.table.find((t) => t.universe === size);
  const q51 = v.fifths.find((q) => q.q === "Q5-Q1");
  let sum = 0;
  const cumulative = v.ic.ic.map((x) => (sum += x ?? 0));
  const tKey = (t: number | null) => (t == null ? undefined : Math.abs(t) >= 2 ? (t > 0 ? "up" : "down") : undefined);
  return (
    <>
      <Panel flush>
        <PanelHead title="结果" note={<>研究于 <span className="num">{when(started)}</span>，用时 {duration(seconds)} · 版本 <span className="num">{r.version}</span>，这个因子研究过 {r.versions} 个版本</>}>
          <Segmented options={SIZES.map((s) => ({ key: s, label: SIZE_LABEL[s] }))} value={size} onChange={setSize} />
        </PanelHead>
        <KpiStrip columns={6}>
          <KpiCell label="平均 IC" value={fixed(row?.IC, 3, true)} tone={tKey(row?.["NW t"] ?? null)} sub={`t ${fixed(row?.["NW t"], 1, true)}（Newey-West）`} />
          <KpiCell label="IC 为正的月份" value={pct(row?.["IC > 0"], 0, false)} sub={`${row?.months ?? "—"} 个月`} />
          <KpiCell label="每月公司数" value={fixed(row?.["stocks / month"], 0)} />
          <KpiCell label="逐年 IC 为正" value={v.years_positive} sub={`2023 年起 ${fixed(v.since_2023, 3, true)}`} />
          <KpiCell label="Q5 − Q1 / 月" value={pct(q51?.mean, 2)} tone={tKey(v.fifths_t)} sub={`t ${fixed(v.fifths_t, 1, true)}，毛收益`} />
          <KpiCell label="和 SUE 的相关" value={v.sue_corr == null ? "—" : fixed(v.sue_corr, 2, true)} sub="行业内排序，每月平均" />
        </KpiStrip>
      </Panel>

      <div className="lab-cols">
        <Panel flush>
          <PanelHead title="累计 IC" note="一直往上 = 每个月都有一点预测力；平了 = 那段时间失效" />
          <SeriesChart x={v.ic.month} series={[{ key: "c", name: "累计 IC", values: cumulative }]} format={(x) => x.toFixed(2)} zero />
        </Panel>
        <Panel flush>
          <PanelHead title="逐年 IC" />
          <Bars rows={v.by_year.map((y) => ({ x: y.year, v: y.ic }))} format={(x) => x.toFixed(3)} name="IC" />
        </Panel>
      </div>

      <div className="lab-cols">
        <Panel flush>
          <PanelHead title="五分组：下个月的平均收益" note="行业内按因子分五组、等权；不扣成本" />
          <Bars rows={v.fifths.filter((q) => q.q !== "Q5-Q1").map((q) => ({ x: q.q, v: q.mean }))} format={(x) => pct(x, 1)} name="平均收益 / 月" />
        </Panel>
        <Panel flush>
          <PanelHead title="衰减：和之后 1 / 3 / 6 / 12 个月收益的 IC" />
          <table>
            <thead>
              <tr>
                <Th>持有</Th>
                <Th align="right">IC</Th>
                <Th align="right">t</Th>
                <Th align="right">月数</Th>
                <Th align="right">IC 自相关</Th>
              </tr>
            </thead>
            <tbody>
              {v.decay.map((d) => (
                <tr key={d.horizon}>
                  <Td num align="left">{d.horizon}</Td>
                  <Td num className={tone(d.IC)}>{fixed(d.IC, 3, true)}</Td>
                  <Td num>{fixed(d["NW t"], 1, true)}</Td>
                  <Td num>{d.months}</Td>
                  <Td num>{fixed(d["IC autocorr"], 2, true)}</Td>
                </tr>
              ))}
            </tbody>
          </table>
          <PanelFoot>
            <span className="ui-meta">多个月的收益互相重叠，所以 t 用更长的 Newey-West 滞后</span>
          </PanelFoot>
        </Panel>
      </div>

      <Panel flush>
        <PanelHead title="四个规模" note="每个月按市值从大到小排名：前 500 名大盘，501–1500 名中盘，1501–3000 名小盘；先切股票池，再在行业内排序" />
        <table>
          <thead>
            <tr>
              <Th>规模</Th>
              <Th align="right">IC</Th>
              <Th align="right">t</Th>
              <Th align="right">IC 为正</Th>
              <Th align="right">月数</Th>
              <Th align="right">每月公司数</Th>
            </tr>
          </thead>
          <tbody>
            {r.table.map((t) => (
              <tr key={t.universe} className={t.universe === size ? "lab-picked" : undefined}>
                <Td className="lab-nowrap">{SIZE_LABEL[t.universe]}</Td>
                <Td num className={tone(t.IC)}>{fixed(t.IC, 3, true)}</Td>
                <Td num>{fixed(t["NW t"], 1, true)}</Td>
                <Td num>{pct(t["IC > 0"], 0, false)}</Td>
                <Td num>{t.months}</Td>
                <Td num>{fixed(t["stocks / month"], 0)}</Td>
              </tr>
            ))}
          </tbody>
        </table>
        <PanelFoot>
          <span className="ui-meta">
            命令行：<span className="num">{command}</span>
          </span>
        </PanelFoot>
      </Panel>
    </>
  );
}

/** The registry's studies of this factor; asked again (`seen`) when a study finishes. */
function History({ name, first, seen }: { name: string; first: Factor; seen: number }) {
  const { data } = useApi(() => (seen ? api.factor(name) : Promise.resolve(first)), [name, seen]);
  const f = data ?? first;
  return (
    <Panel flush>
      <PanelHead title="实验登记" note={`registry/ 里 ${f.name} 的 ${f.history.length} 次研究，新的在上；10/28 之前的按 3 亿 / 10 亿 / 100 亿以上登记，大中小盘显示为 —`} />
      {f.history.length ? (
        <table>
          <thead>
            <tr>
              <Th>时间</Th>
              <Th>区间 · 口径</Th>
              <Th>版本</Th>
              {SIZES.map((s) => (
                <Th key={s} align="right">
                  {SIZE_LABEL[s]}
                </Th>
              ))}
            </tr>
          </thead>
          <tbody>
            {f.history.map((e) => (
              <tr key={e.id}>
                <Td num align="left">{when(e.created)}</Td>
                <Td num align="left">
                  {String(e.config.start)} → {String(e.config.end)} · {String(e.config.universe)}
                </Td>
                <Td num align="left">
                  <Pill mono>{e.version}</Pill>
                </Td>
                {SIZES.map((s) => (
                  <Td key={s} num>
                    {icT(e, s)}
                  </Td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Empty>还没有研究过：在上面跑一次，或者 python -m qf study {f.name} --start 2021-01-01 --end 2026-08-31</Empty>
      )}
    </Panel>
  );
}
