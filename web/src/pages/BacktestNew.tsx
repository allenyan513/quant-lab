/** 新建回测：选策略、起止日期、参数（默认值来自策略的 config.json）、评估几个月。提交后跳到详情页。 */
import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { post } from "../api/client";
import { useApi } from "../api/hooks";
import type { Strategies } from "../api/types";
import { useToast } from "../components/Toast";
import { Empty, Load } from "../components/states";
import { PageHead } from "../components/ui";

export default function BacktestNew() {
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const toast = useToast();
  const q = useApi<Strategies>("/strategies");
  const [project, setProject] = useState(sp.get("project") ?? "");
  const [start, setStart] = useState("2008-01-01");
  const [end, setEnd] = useState("");
  const [evaluate, setEvaluate] = useState("12");
  const [pairs, setPairs] = useState<[string, string][]>([]);
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);

  const strategy = q.data?.strategies.find((s) => s.name === project);
  useEffect(() => {
    if (!project && q.data?.strategies.length) setProject(q.data.strategies[0].name);
  }, [q.data, project]);
  useEffect(() => {
    setPairs(Object.entries(strategy?.params ?? {}).map(([k, v]) => [k, String(v)]));
  }, [strategy]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      const params = Object.fromEntries(pairs.filter(([k]) => k.trim()).map(([k, v]) => [k.trim(), v]));
      const r = await post<{ run_id: string }>("/backtests", { project, start, end: end || start, params, evaluate: evaluate ? Number(evaluate) : null });
      toast(`回测 ${r.run_id} 已提交`);
      nav(`/backtests/${r.run_id}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };
  const setPair = (i: number, j: 0 | 1, v: string) => setPairs((ps) => ps.map((p, k) => (k === i ? ((j === 0 ? [v, p[1]] : [p[0], v]) as [string, string]) : p)));

  return (
    <>
      <PageHead title="新建回测" sub="提交后在云上（本地开发是后台线程）跑，跑完自动评估" />
      <Load q={q}>
        {(d) =>
          !d.strategies.length ? (
            <Empty>strategies/ 下没有策略。</Empty>
          ) : (
            <form className="panel stack" style={{ maxWidth: 640 }} onSubmit={submit}>
              <label className="field">
                策略
                <select value={project} onChange={(e) => setProject(e.target.value)}>
                  {d.strategies.map((s) => (
                    <option key={s.name}>{s.name}</option>
                  ))}
                </select>
              </label>
              {strategy?.doc && <div className="meta">{strategy.doc}</div>}
              <div className="inline">
                <label className="field">
                  开始
                  <input type="date" value={start} onChange={(e) => setStart(e.target.value)} required />
                </label>
                <label className="field">
                  结束
                  <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} required />
                </label>
                <label className="field">
                  评估几个月（空 = 不评估）
                  <input type="number" min={1} max={36} value={evaluate} onChange={(e) => setEvaluate(e.target.value)} style={{ width: 120 }} />
                </label>
              </div>
              <div className="field">
                参数（键值对；策略用 get_parameter 读）
                {pairs.map(([k, v], i) => (
                  <div key={i} className="inline">
                    <input value={k} onChange={(e) => setPair(i, 0, e.target.value)} placeholder="名字" style={{ width: 160 }} />
                    <input value={v} onChange={(e) => setPair(i, 1, e.target.value)} placeholder="值" style={{ width: 200 }} />
                    <button type="button" className="small" onClick={() => setPairs((ps) => ps.filter((_, k2) => k2 !== i))}>
                      删掉
                    </button>
                  </div>
                ))}
                <div>
                  <button type="button" className="small" onClick={() => setPairs((ps) => [...ps, ["", ""]])}>
                    加一个参数
                  </button>
                </div>
              </div>
              {error && <div className="alert block">{error}</div>}
              <div>
                <button className="primary" disabled={busy || !project || !start || !end}>
                  {busy ? "提交中…" : "提交回测"}
                </button>
              </div>
            </form>
          )
        }
      </Load>
    </>
  );
}
