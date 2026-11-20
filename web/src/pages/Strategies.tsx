/** 策略：strategies/ 下每个文件夹，只读。 */
import { Link } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Strategies as S } from "../api/types";
import { Table } from "../components/Table";
import { Load } from "../components/states";
import { PageHead, Pass, Pill, RunStatus } from "../components/ui";
import { signed, time } from "../lib/format";
import { params } from "./Backtests";

export default function Strategies() {
  const q = useApi<S>("/strategies");
  return (
    <>
      <PageHead title="策略" sub="仓库里 strategies/ 下的策略文件（QC 写法）。改代码在仓库里改，这里只读" />
      <Load q={q}>
        {(d) => (
          <div className="panel flush">
            <Table
              rows={d.strategies}
              rowKey={(s) => s.name}
              empty="strategies/ 下没有策略。"
              cols={[
                {
                  key: "name",
                  title: "策略",
                  className: "wrap",
                  render: (s) => (
                    <div>
                      <Link to={`/strategies/${s.name}`}>{s.name}</Link>
                      {s.live && (
                        <>
                          {" "}
                          <Pill cls="ok">线上在跑</Pill>
                        </>
                      )}
                      <div className="meta">{s.description || s.doc}</div>
                    </div>
                  ),
                },
                { key: "files", title: "文件", render: (s) => <span className="meta">{s.files.length} 个</span>, sort: (s) => s.files.length },
                { key: "params", title: "默认参数", render: (s) => <code>{params(s.params)}</code>, sort: false },
                { key: "backtests", title: "回测", num: true },
                {
                  key: "latest",
                  title: "最近一次回测",
                  sort: (s) => s.latest?.started_at,
                  render: (s) =>
                    s.latest ? (
                      <span className="inline">
                        <Link to={`/backtests/${s.latest.run_id}`} className="num">
                          {time(s.latest.started_at)}
                        </Link>
                        <RunStatus status={s.latest.status} />
                        {s.latest.summary && (
                          <>
                            <span className="num">主指标 {signed(s.latest.summary.main)}</span>
                            <Pass ok={s.latest.summary.passed} />
                          </>
                        )}
                      </span>
                    ) : (
                      "—"
                    ),
                },
              ]}
            />
          </div>
        )}
      </Load>
    </>
  );
}
