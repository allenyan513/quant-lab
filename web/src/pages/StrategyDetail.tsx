/** 一个策略：文件列表和代码（只读，带行号）、它的回测、"用它新建回测"。 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Backtests as B, Strategies } from "../api/types";
import { CodeLines, DataTable, ErrorBox, Load, Pass, RunStatus } from "../components/console";
import { HeadAction, PageHead, PageSection } from "../design/public-chrome";
import { Empty, Loading, Panel, PanelHead, Pill } from "../design/ui";
import { num, signed, time } from "../lib/format";
import { params } from "./Backtests";
import { useBase } from "../lib/product";

export default function StrategyDetail() {
  const base = useBase();
  const { name = "" } = useParams();
  const all = useApi<Strategies>("/strategies");
  const runs = useApi<B>(`/backtests${qs({ name })}`);
  const s = all.data?.strategies.find((x) => x.name === name);
  const [file, setFile] = useState("main.py");
  const code = useApi<string>(s ? `/strategies/${encodeURIComponent(name)}/files/${file}` : null, { text: true });
  return (
    <>
      <PageHead title={`算法 · ${name}`} lede={s?.description || s?.doc} action={<HeadAction href={`${base}/backtests/new?project=${name}`}>用它新建回测</HeadAction>} />
      <PageSection pad="bottom">
        <Load q={all} what="策略">
          {() =>
            !s ? (
              <Panel flush>
                <Empty>没有这个策略。</Empty>
              </Panel>
            ) : (
              <div className="cx-stack">
                <div className="cx-inline">
                  {s.live && <Pill tone="up">线上在跑</Pill>}
                  <span className="ui-meta">默认参数：</span>
                  <span className="num">{params(s.params)}</span>
                </div>
                <div className="cx-side">
                  <Panel flush>
                    <PanelHead title="文件" note={`${s.files.length} 个`} />
                    <div className="cx-files">
                      {s.files.map((f) => (
                        <button key={f} type="button" aria-pressed={f === file} onClick={() => setFile(f)}>
                          {f}
                        </button>
                      ))}
                    </div>
                  </Panel>
                  <Panel flush>
                    <PanelHead title={<span className="num">{file}</span>} note="只读" />
                    {code.error ? <ErrorBox error={code.error} retry={code.reload} /> : code.data === undefined ? <Loading what="代码" /> : <CodeLines lines={code.data.split("\n")} />}
                  </Panel>
                </div>
                <Load q={runs} what="回测">
                  {(d) => (
                    <DataTable
                      head={<PanelHead title="它的回测" note={`${d.backtests.length} 次`} />}
                      rows={d.backtests}
                      rowKey={(r) => r.run_id}
                      empty={
                        <>
                          还没有回测。<Link to={`${base}/backtests/new?project=${name}`} className="c-accent-ink">新建一个</Link>
                        </>
                      }
                      cols={[
                        { key: "started_at", title: "开始", render: (r) => <Link to={`${base}/backtests/${r.run_id}`} className="num c-accent-ink">{time(r.started_at)}</Link> },
                        { key: "params", title: "参数", render: (r) => <span className="num">{params(r.params)}</span>, sort: false },
                        { key: "status", title: "状态", render: (r) => <RunStatus status={r.status} /> },
                        { key: "main", title: "主指标", num: true, render: (r) => signed(r.summary?.main), sort: (r) => r.summary?.main },
                        { key: "main_t", title: "t", num: true, render: (r) => num(r.summary?.main_t), sort: (r) => r.summary?.main_t },
                        { key: "passed", title: "过线", render: (r) => (r.summary ? <Pass ok={r.summary.passed} /> : "—"), sort: false },
                      ]}
                    />
                  )}
                </Load>
              </div>
            )
          }
        </Load>
      </PageSection>
    </>
  );
}
