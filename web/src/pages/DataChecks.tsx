/** 检查：选日期 → 每项检查的结果和说明。阻断级不通过的置顶（后端已经排好）。 */
import { useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Checks } from "../api/types";
import { Empty, Load } from "../components/states";
import { PageHead, Pill, Tabs } from "../components/ui";
import { time } from "../lib/format";
import { DATA_TABS } from "./Data";

export default function DataChecks() {
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const q = useApi<Checks>(`/data/checks${qs({ day: sp.get("day") })}`);
  return (
    <>
      <PageHead title="数据" sub="每次数据更新跑的检查：阻断级不过就不提交，提醒级只记下" />
      <Tabs items={DATA_TABS} />
      <Load q={q}>
        {(c) =>
          !c.day ? (
            <Empty>还没有检查结果（每日任务更新数据时写入）。</Empty>
          ) : (
            <div className="stack">
              <div className="toolbar">
                <label className="field">
                  更新到的交易日
                  <select value={c.day} onChange={(e) => nav(`/data/checks?day=${e.target.value}`)}>
                    {c.days.map((d) => (
                      <option key={d}>{d}</option>
                    ))}
                  </select>
                </label>
                <span className="meta">
                  {c.checks.filter((x) => !x.ok).length} 项没过 / 共 {c.checks.length} 项
                </span>
              </div>
              <div className="panel flush">
                <div className="table-wrap">
                  <table>
                    <thead>
                      <tr>
                        <th>结果</th>
                        <th>检查</th>
                        <th>级别</th>
                        <th>说明</th>
                        <th>时间</th>
                      </tr>
                    </thead>
                    <tbody>
                      {c.checks.map((x) => (
                        <tr key={x.name}>
                          <td>
                            <Pill cls={x.ok ? "ok" : x.level === "block" ? "bad" : "warn"}>{x.ok ? "通过" : "没过"}</Pill>
                          </td>
                          <td>
                            <code>{x.name}</code>
                          </td>
                          <td>{x.level === "block" ? "阻断" : "提醒"}</td>
                          <td className="wrap">{x.detail}</td>
                          <td className="num meta">{time(x.checked_at)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </div>
          )
        }
      </Load>
    </>
  );
}
