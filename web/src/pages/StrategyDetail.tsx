/** One algorithm: file list and code (read only, with line numbers), and its backtests. */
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

export default function StrategyDetail() {
  const { name = "" } = useParams();
  const all = useApi<Strategies>("/strategies");
  const runs = useApi<B>(`/backtests${qs({ name })}`);
  const s = all.data?.strategies.find((x) => x.name === name);
  const [file, setFile] = useState("main.py");
  const code = useApi<string>(s ? `/strategies/${encodeURIComponent(name)}/files/${file}` : null, { text: true });
  return (
    <>
      <PageHead title={`Algorithm · ${name}`} lede={s?.description || s?.doc} action={<HeadAction href={`/strategy/${name}`}>Strategy page</HeadAction>} />
      <PageSection pad="bottom">
        <Load q={all} what="strategies">
          {() =>
            !s ? (
              <Panel flush>
                <Empty>No such strategy.</Empty>
              </Panel>
            ) : (
              <div className="cx-stack">
                <div className="cx-inline">
                  {s.live && <Pill tone="up">Live</Pill>}
                  <span className="ui-meta">Default parameters:</span>
                  <span className="num">{params(s.params)}</span>
                </div>
                <div className="cx-side">
                  <Panel flush>
                    <PanelHead title="Files" note={`${s.files.length} files`} />
                    <div className="cx-files">
                      {s.files.map((f) => (
                        <button key={f} type="button" aria-pressed={f === file} onClick={() => setFile(f)}>
                          {f}
                        </button>
                      ))}
                    </div>
                  </Panel>
                  <Panel flush>
                    <PanelHead title={<span className="num">{file}</span>} note="Read-only" />
                    {code.error ? <ErrorBox error={code.error} retry={code.reload} /> : code.data === undefined ? <Loading what="code" /> : <CodeLines lines={code.data.split("\n")} />}
                  </Panel>
                </div>
                <Load q={runs} what="backtests">
                  {(d) => (
                    <DataTable
                      head={<PanelHead title="Its backtests" note={`${d.backtests.length} runs`} />}
                      rows={d.backtests}
                      rowKey={(r) => r.run_id}
                      empty={
                        <>
                          No backtests yet. Run <code className="num">ql backtest {name} --start … --end …</code> on your machine.
                        </>
                      }
                      cols={[
                        { key: "started_at", title: "Started", render: (r) => <Link to={`/backtests/${r.run_id}`} className="num c-accent-ink">{time(r.started_at)}</Link> },
                        { key: "params", title: "Parameters", render: (r) => <span className="num">{params(r.params)}</span>, sort: false },
                        { key: "status", title: "Status", render: (r) => <RunStatus status={r.status} /> },
                        { key: "main", title: "Main metric", num: true, render: (r) => signed(r.summary?.main), sort: (r) => r.summary?.main },
                        { key: "main_t", title: "t", num: true, render: (r) => num(r.summary?.main_t), sort: (r) => r.summary?.main_t },
                        { key: "passed", title: "Passed", render: (r) => (r.summary ? <Pass ok={r.summary.passed} /> : "—"), sort: false },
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
