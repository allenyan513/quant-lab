/** Strategies: every folder under strategies/, read only. */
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
      <PageHead title="Algorithms" lede="This strategy's algorithm files (under strategies/, written the QuantConnect way) and their latest backtest" action={<HeadAction href={`${base}/backtests`}>All backtests</HeadAction>} />
      <PageSection pad="bottom">
        <Load q={q} what="strategies">
          {(d) => (
            <DataTable
              rows={d.strategies.filter((s) => !mine || mine.includes(s.name))}
              rowKey={(s) => s.name}
              empty="This strategy has no algorithm files yet."
              cols={[
                {
                  key: "name",
                  title: "Algorithm",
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
                              <Pill tone="up">Live</Pill>
                            </>
                          )}
                        </>
                      }
                      secondary={s.description || s.doc}
                    />
                  ),
                },
                { key: "files", title: "Files", num: true, width: 64, render: (s) => `${s.files.length}`, sort: (s) => s.files.length },
                { key: "params", title: "Default parameters", width: 140, render: (s) => <span className="num">{params(s.params)}</span>, sort: false },
                { key: "backtests", title: "Backtests", num: true, width: 64 },
                {
                  key: "latest",
                  title: "Latest backtest",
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
                            <span className="num">Main metric {signed(s.latest.summary.main)}</span>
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
