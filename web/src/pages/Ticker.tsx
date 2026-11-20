/** 一只股票的评级历史：名次百分位的线（点的颜色是档位），几个模型可以叠在一起。 */
import { useEffect, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { TickerHistory } from "../api/types";
import { TickerChart } from "../charts";
import { Table } from "../components/Table";
import { Empty, Load } from "../components/states";
import { GradeTag, PageHead, Tabs } from "../components/ui";
import { int, num } from "../lib/format";
import { GRADES, REASONS } from "../lib/grades";
import { GRADE_TABS } from "./Grades";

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
      <PageHead title="评级" sub="一只股票在各个模型下的评级历史" />
      <Tabs items={GRADE_TABS} />
      <form className="toolbar" onSubmit={submit}>
        <label className="field">
          代码
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="例如 AAPL" style={{ width: 160 }} />
        </label>
        <button className="primary">查看</button>
      </form>
      {!ticker ? (
        <Empty>输入一个代码。</Empty>
      ) : (
        <Load q={q}>
          {(h) =>
            !h.rows.length ? (
              <Empty>{h.ticker} 没有评级记录。</Empty>
            ) : (
              <div className="stack">
                <div className="inline">
                  {h.models.map((m) => (
                    <label key={m} className="check">
                      <input
                        type="checkbox"
                        checked={shown.includes(m)}
                        onChange={(e) => setShown((s) => (e.target.checked ? [...s, m] : s.filter((x) => x !== m)))}
                      />
                      {m}
                    </label>
                  ))}
                </div>
                <TickerChart h={h} models={shown} />
                <div className="panel flush">
                  <Table
                    rows={h.rows.filter((r) => shown.includes(r.model_version))}
                    rowKey={(r) => `${r.as_of}|${r.model_version}`}
                    sort={{ key: "as_of", desc: true }}
                    cols={[
                      { key: "as_of", title: "日期", render: (r) => <span className="num">{r.as_of}</span> },
                      { key: "model_version", title: "模型" },
                      { key: "grade", title: "档位", render: (r) => <GradeTag grade={r.grade} />, sort: (r) => (r.grade ? GRADES.indexOf(r.grade) : null) },
                      { key: "rank", title: "名次", num: true, render: (r) => int(r.rank) },
                      { key: "percentile", title: "百分位", num: true, render: (r) => num(r.percentile, 1) },
                      { key: "reason", title: "未评级的原因", render: (r) => (r.reason ? REASONS[r.reason] ?? r.reason : "") },
                    ]}
                  />
                </div>
              </div>
            )
          }
        </Load>
      )}
    </>
  );
}
