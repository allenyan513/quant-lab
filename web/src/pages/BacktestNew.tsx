/** 新建回测：选策略、起止日期、参数（默认值来自策略的 config.json）、评估几个月。提交后跳到详情页。 */
import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { post } from "../api/client";
import { useApi } from "../api/hooks";
import type { Strategies } from "../api/types";
import { Button, fieldStyle, Load, useToast } from "../components/console";
import { HeadAction, PageHead, PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Chip, Empty, Panel, PanelFoot, PanelHead, Pill } from "../design/ui";
import { useBase, useProductInfo } from "../lib/product";

export default function BacktestNew() {
  const base = useBase();
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const toast = useToast();
  const raw = useApi<Strategies>("/strategies"); // 算法文件不多，在前端按策略筛就行
  const mine = useProductInfo()?.algorithms;
  const q = { ...raw, data: raw.data && mine ? { strategies: raw.data.strategies.filter((s) => mine.includes(s.name)) } : raw.data };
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
      nav(`${base}/backtests/${r.run_id}`);
    } catch (err) {
      setError((err as Error).message);
      setBusy(false);
    }
  };
  const setPair = (i: number, j: 0 | 1, v: string) => setPairs((ps) => ps.map((p, k) => (k === i ? ((j === 0 ? [v, p[1]] : [p[0], v]) as [string, string]) : p)));

  return (
    <>
      <PageHead title="新建回测" lede="选一个算法和起止日期，跑完自动上尺子" action={<HeadAction href={`${base}/backtests`}>回测列表</HeadAction>} />
      <PageSection pad="bottom">
        <Load q={q} what="策略">
          {(d) =>
            !d.strategies.length ? (
              <Panel flush>
                <Empty>strategies/ 下没有策略。</Empty>
              </Panel>
            ) : (
              <form onSubmit={submit} className="cx-measure">
                <Panel flush>
                  <PanelHead title="回测的设置" note={strategy?.doc} />
                  <div className="cx-dialog-body">
                    <Field label="策略">
                      <select value={project} onChange={(e) => setProject(e.target.value)} style={fieldStyle}>
                        {d.strategies.map((s) => (
                          <option key={s.name}>{s.name}</option>
                        ))}
                      </select>
                    </Field>
                    <div className="cx-toolbar">
                      <Field label="开始">
                        <input type="date" value={start} onChange={(e) => setStart(e.target.value)} required style={fieldStyle} />
                      </Field>
                      <Field label="结束">
                        <input type="date" value={end} onChange={(e) => setEnd(e.target.value)} required style={fieldStyle} />
                      </Field>
                      <Field label="评估几个月（空 = 不评估）">
                        <input type="number" min={1} max={36} value={evaluate} onChange={(e) => setEvaluate(e.target.value)} style={{ ...fieldStyle, width: 120 }} />
                      </Field>
                    </div>
                    <Field label="参数（键值对；策略用 get_parameter 读）">
                      <div className="cx-stack-sm">
                        {pairs.map(([k, v], i) => (
                          <div key={i} className="cx-inline">
                            <input value={k} onChange={(e) => setPair(i, 0, e.target.value)} placeholder="名字" style={{ ...fieldStyle, width: 160 }} />
                            <input value={v} onChange={(e) => setPair(i, 1, e.target.value)} placeholder="值" style={{ ...fieldStyle, width: 200 }} />
                            <Chip onClick={() => setPairs((ps) => ps.filter((_, k2) => k2 !== i))}>删掉</Chip>
                          </div>
                        ))}
                        <div>
                          <Chip onClick={() => setPairs((ps) => [...ps, ["", ""]])}>加一个参数</Chip>
                        </div>
                      </div>
                    </Field>
                  </div>
                  <PanelFoot>
                    <span className="cx-inline">{error && <><Pill tone="down">没成功</Pill><span className="c-down">{error}</span></>}</span>
                    <Button kind="primary" type="submit" disabled={busy || !project || !start || !end}>
                      {busy ? "提交中…" : "提交回测"}
                    </Button>
                  </PanelFoot>
                </Panel>
              </form>
            )
          }
        </Load>
      </PageSection>
    </>
  );
}
