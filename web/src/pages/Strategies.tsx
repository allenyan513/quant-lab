/** 策略：strategies/ 下每个文件夹，只读。 */
import { Link } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Strategies as S } from "../api/types";
import { DataTable, Load, Pass, RunStatus } from "../components/console";
import { HeadAction, PageHead, PageSection } from "../design/public-chrome";
import { Pill, Stack } from "../design/ui";
import { signed, time } from "../lib/format";
import { params } from "./Backtests";
import { useBase, useProductInfo } from "../lib/product";

export default function Strategies() {
  const base = useBase();
  const q = useApi<S>("/strategies");
  const mine = useProductInfo()?.algorithms;
  return (
    <>
      <PageHead title="算法" lede="这个策略的算法文件（strategies/ 下，照 QuantConnect 的写法）和最近一次回测的结果" action={<HeadAction href={`${base}/backtests`}>回测列表</HeadAction>} />
      <PageSection pad="bottom">
        <Load q={q} what="策略">
          {(d) => (
            <DataTable
              rows={d.strategies.filter((s) => !mine || mine.includes(s.name))}
              rowKey={(s) => s.name}
              empty="这个策略还没有算法文件。"
              cols={[
                {
                  key: "name",
                  title: "算法",
                  wrap: true,
                  render: (s) => (
                    <Stack
                      primary={
                        <>
                          <Link to={`${base}/algorithms/${s.name}`} className="c-accent-ink num">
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
                        <Link to={`${base}/backtests/${s.latest.run_id}`} className="num c-accent-ink">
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
