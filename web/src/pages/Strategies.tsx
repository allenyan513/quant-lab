/** 策略：strategies/ 下每个文件夹，只读。 */
import { Link } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Strategies as S } from "../api/types";
import { DataTable, Load, Pass, RunStatus } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Pill, Stack } from "../design/ui";
import { signed, time } from "../lib/format";
import { params } from "./Backtests";

export default function Strategies() {
  const q = useApi<S>("/strategies");
  return (
    <>
      <PageHead title="策略" lede="写好的策略和它们最近一次回测的结果" />
      <PageSection pad="bottom">
        <Load q={q} what="策略">
          {(d) => (
            <DataTable
              rows={d.strategies}
              rowKey={(s) => s.name}
              empty="strategies/ 下没有策略。"
              cols={[
                {
                  key: "name",
                  title: "策略",
                  wrap: true,
                  render: (s) => (
                    <Stack
                      primary={
                        <>
                          <Link to={`/strategies/${s.name}`} className="c-accent-ink num">
                            {s.name}
                          </Link>
                          {s.live && (
                            <>
                              {" "}
                              <Pill tone="up">线上在跑</Pill>
                            </>
                          )}
                        </>
                      }
                      secondary={s.description || s.doc}
                    />
                  ),
                },
                { key: "files", title: "文件", num: true, width: 64, render: (s) => `${s.files.length} 个`, sort: (s) => s.files.length },
                { key: "params", title: "默认参数", width: 140, render: (s) => <span className="num">{params(s.params)}</span>, sort: false },
                { key: "backtests", title: "回测", num: true, width: 64 },
                {
                  key: "latest",
                  title: "最近一次回测",
                  width: 320,
                  sort: (s) => s.latest?.started_at,
                  render: (s) =>
                    s.latest ? (
                      <span className="cx-inline">
                        <Link to={`/backtests/${s.latest.run_id}`} className="num c-accent-ink">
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
          )}
        </Load>
      </PageSection>
    </>
  );
}
