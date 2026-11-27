/** Checks: pick a date -> result and explanation of each check. Failed blocking checks are on top (the backend already sorts them). */
import { useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Checks } from "../api/types";
import { DataTable, fieldStyle, InlineField, Load, Tools } from "../components/console";
import { PageSection } from "../design/public-chrome";
import { Empty, Panel, Pill } from "../design/ui";
import { time } from "../lib/format";
import { DataHead } from "./Data";

export default function DataChecks() {
  const [sp] = useSearchParams();
  const nav = useNavigate();
  const q = useApi<Checks>(`/data/checks${qs({ day: sp.get("day") })}`);
  return (
    <>
      <DataHead lede="Checks run on every data update: a failed blocking check stops the update; warnings are only recorded" />
      <PageSection pad="bottom">
        <Load q={q} what="check results">
          {(c) =>
            !c.day ? (
              <Panel flush>
                <Empty>No check results yet (written when the daily job updates the data).</Empty>
              </Panel>
            ) : (
              <div className="cx-stack">
                <Tools>
                  <InlineField label="Updated through">
                    <select value={c.day} onChange={(e) => nav(`/data/checks?day=${e.target.value}`)} style={fieldStyle}>
                      {c.days.map((d) => (
                        <option key={d}>{d}</option>
                      ))}
                    </select>
                  </InlineField>
                  <span className="ui-meta">
                    {c.checks.filter((x) => !x.ok).length} failed / {c.checks.length} total
                  </span>
                </Tools>
                <DataTable
                  rows={c.checks}
                  rowKey={(x) => x.name}
                  cols={[
                    { key: "ok", title: "Result", width: 72, render: (x) => <Pill tone={x.ok ? "up" : x.level === "block" ? "down" : "warn"}>{x.ok ? "Pass" : "Fail"}</Pill> },
                    { key: "name", title: "Check", width: 220, render: (x) => <span className="num">{x.name}</span> },
                    { key: "level", title: "Level", width: 64, render: (x) => (x.level === "block" ? "Block" : "Warn") },
                    { key: "detail", title: "Detail", wrap: true, sort: false },
                    { key: "checked_at", title: "Time", num: true, width: 150, render: (x) => time(x.checked_at), color: "var(--muted)" },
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
