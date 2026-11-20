/** 一只股票的评级历史：名次百分位的线（点的颜色是档位），几个模型可以叠在一起。 */
import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { TickerHistory } from "../api/types";
import { TickerChart } from "../charts";
import { Button, DataTable, fieldStyle, Load } from "../components/console";
import { GradeBadge } from "../design/grade-badge";
import { PageHead, PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Chip, Empty, Panel } from "../design/ui";
import { int, num } from "../lib/format";
import { GRADES, REASONS } from "../lib/grades";
import { GradeTabs } from "./Grades";

export default function Ticker() {
  const { ticker } = useParams();
  const nav = useNavigate();
  const [text, setText] = useState(ticker ?? "");
  const q = useApi<TickerHistory>(ticker ? `/tickers/${encodeURIComponent(ticker)}` : null);
  const [shown, setShown] = useState<string[]>([]);
  useEffect(() => setShown(q.data?.models ?? []), [q.data]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (text.trim()) nav(`/tickers/${encodeURIComponent(text.trim().toUpperCase())}`);
  };
  return (
    <>
      <PageHead title="评级" lede="一只股票在各个模型下的评级历史" />
      <GradeTabs />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <form className="cx-toolbar" onSubmit={submit}>
            <Field label="代码">
              <input value={text} onChange={(e) => setText(e.target.value)} placeholder="例如 AAPL" style={{ ...fieldStyle, width: 160 }} />
            </Field>
            <Button kind="primary" type="submit">
              查看
            </Button>
          </form>
          {!ticker ? (
            <Panel flush>
              <Empty>输入一个代码。</Empty>
            </Panel>
          ) : (
            <Load q={q} what="评级历史">
              {(h) =>
                !h.rows.length ? (
                  <Panel flush>
                    <Empty>{h.ticker} 没有评级记录。</Empty>
                  </Panel>
                ) : (
                  <div className="cx-stack">
                    <div className="chip-row">
                      {h.models.map((m) => (
                        <Chip key={m} pressed={shown.includes(m)} onClick={() => setShown((s) => (s.includes(m) ? s.filter((x) => x !== m) : [...s, m]))}>
                          {m}
                        </Chip>
                      ))}
                    </div>
                    <TickerChart h={h} models={shown} />
                    <DataTable
                      rows={h.rows.filter((r) => shown.includes(r.model_version))}
                      rowKey={(r) => `${r.as_of}|${r.model_version}`}
                      sort={{ key: "as_of", desc: true }}
                      cols={[
                        { key: "as_of", title: "日期", render: (r) => <span className="num">{r.as_of}</span> },
                        { key: "model_version", title: "模型" },
                        { key: "grade", title: "档位", render: (r) => <GradeBadge grades={[r.grade]} ticker={h.ticker} />, sort: (r) => (r.grade ? GRADES.indexOf(r.grade) : null) },
                        { key: "rank", title: "名次", num: true, render: (r) => int(r.rank) },
                        { key: "percentile", title: "百分位", num: true, render: (r) => num(r.percentile, 1) },
                        { key: "reason", title: "未评级的原因", render: (r) => (r.reason ? REASONS[r.reason] ?? r.reason : ""), color: "var(--muted)" },
                      ]}
                    />
                  </div>
                )
              }
            </Load>
          )}
        </div>
      </PageSection>
    </>
  );
}
