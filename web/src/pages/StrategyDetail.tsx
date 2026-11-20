/** 一个策略：文件树和代码（只读，带行号）、它的回测、"用它新建回测"。 */
import { useState } from "react";
import { Link, useParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Backtests as B, Strategies } from "../api/types";
import { Table } from "../components/Table";
import { Empty, ErrorBox, Load, Skeleton } from "../components/states";
import { PageHead, Pass, Pill, RunStatus } from "../components/ui";
import { num, signed, time } from "../lib/format";
import { params } from "./Backtests";

export default function StrategyDetail() {
  const { name = "" } = useParams();
  const all = useApi<Strategies>("/strategies");
  const runs = useApi<B>(`/backtests${qs({ name })}`);
  const s = all.data?.strategies.find((x) => x.name === name);
  const [file, setFile] = useState("main.py");
  const code = useApi<string>(s ? `/strategies/${encodeURIComponent(name)}/files/${file}` : null, { text: true });
  return (
    <>
      <PageHead title={`策略 · ${name}`} sub={s?.description || s?.doc}>
        <Link to="/strategies">← 策略列表</Link>
        <Link to={`/backtests/new?project=${name}`} className="btn primary">
          用它新建回测
        </Link>
      </PageHead>
      <Load q={all}>
        {() =>
          !s ? (
            <Empty>没有这个策略。</Empty>
          ) : (
            <div className="stack">
              <div className="inline">
                {s.live && <Pill cls="ok">线上在跑</Pill>}
                <span className="meta">默认参数：</span>
                <code>{params(s.params)}</code>
              </div>
              <div className="row" style={{ alignItems: "flex-start" }}>
                <div className="panel files" style={{ flex: "0 0 220px" }}>
                  <h2>文件</h2>
                  {s.files.map((f) => (
                    <a key={f} href="#" className={f === file ? "active" : ""} onClick={(e) => (e.preventDefault(), setFile(f))}>
                      {f}
                    </a>
                  ))}
                </div>
                <div className="panel" style={{ flex: "1 1 600px" }}>
                  <div className="panel-head">
                    <h2 className="num">{file}</h2>
                    <span className="meta">只读</span>
                  </div>
                  {code.error ? (
                    <ErrorBox error={code.error} retry={code.reload} />
                  ) : code.data === undefined ? (
                    <Skeleton rows={12} />
                  ) : (
                    <div className="code">
                      <table>
                        <tbody>
                          {code.data.split("\n").map((l, i) => (
                            <tr key={i}>
                              <td className="ln">{i + 1}</td>
                              <td>{l}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              </div>
              <div className="panel flush">
                <div className="panel-head">
                  <h2>它的回测</h2>
                </div>
                <Load q={runs}>
                  {(d) => (
                    <Table
                      rows={d.backtests}
                      rowKey={(r) => r.run_id}
                      empty={
                        <>
                          还没有回测。<Link to={`/backtests/new?project=${name}`}>新建一个</Link>
                        </>
                      }
                      cols={[
                        { key: "started_at", title: "开始", render: (r) => <Link to={`/backtests/${r.run_id}`} className="num">{time(r.started_at)}</Link> },
                        { key: "params", title: "参数", render: (r) => <code>{params(r.params)}</code>, sort: false },
                        { key: "status", title: "状态", render: (r) => <RunStatus status={r.status} /> },
                        { key: "main", title: "主指标", num: true, render: (r) => signed(r.summary?.main), sort: (r) => r.summary?.main },
                        { key: "main_t", title: "t", num: true, render: (r) => num(r.summary?.main_t), sort: (r) => r.summary?.main_t },
                        { key: "passed", title: "过线", render: (r) => (r.summary ? <Pass ok={r.summary.passed} /> : "—"), sort: false },
                      ]}
                    />
                  )}
                </Load>
              </div>
            </div>
          )
        }
      </Load>
    </>
  );
}
