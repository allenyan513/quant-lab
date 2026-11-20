/** 检查：选日期 → 每项检查的结果和说明。阻断级不通过的置顶（后端已经排好）。 */
import { useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Checks } from "../api/types";
import { DataTable, fieldStyle, Load } from "../components/console";
import { PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Empty, Panel, Pill } from "../design/ui";
import { time } from "../lib/format";
import { DataHead } from "./Data";

export default function DataChecks() {
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const q = useApi<Checks>(`/data/checks${qs({ day: sp.get("day") })}`);
  return (
    <>
      <DataHead lede="每次数据更新跑的检查：阻断级没过就不更新，提醒级只记下" />
      <PageSection pad="bottom">
        <Load q={q} what="检查结果">
          {(c) =>
            !c.day ? (
              <Panel flush>
                <Empty>还没有检查结果（每日任务更新数据时写入）。</Empty>
              </Panel>
            ) : (
              <div className="cx-stack">
                <div className="cx-toolbar">
                  <Field label="更新到的交易日">
                    <select value={c.day} onChange={(e) => nav(`/data/checks?day=${e.target.value}`)} style={fieldStyle}>
                      {c.days.map((d) => (
                        <option key={d}>{d}</option>
                      ))}
                    </select>
                  </Field>
                  <span className="ui-meta">
                    {c.checks.filter((x) => !x.ok).length} 项没过 / 共 {c.checks.length} 项
                  </span>
                </div>
                <DataTable
                  rows={c.checks}
                  rowKey={(x) => x.name}
                  cols={[
                    { key: "ok", title: "结果", render: (x) => <Pill tone={x.ok ? "up" : x.level === "block" ? "down" : "warn"}>{x.ok ? "通过" : "没过"}</Pill> },
                    { key: "name", title: "检查", render: (x) => <span className="num">{x.name}</span> },
                    { key: "level", title: "级别", render: (x) => (x.level === "block" ? "阻断" : "提醒") },
                    { key: "detail", title: "说明", wrap: true, sort: false },
                    { key: "checked_at", title: "时间", num: true, render: (x) => time(x.checked_at), color: "var(--muted)" },
                  ]}
                />
              </div>
            )
          }
        </Load>
      </PageSection>
    </>
  );
}
