/** 数据：数据集目录和数据版本。检查、复核、单只证券在各自的页里（同一组分页）。 */
import { Link, useLocation } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Checks, Tables, Versions } from "../api/types";
import { BlockedCard } from "../components/BlockedCard";
import { DataTable, Load } from "../components/console";
import { PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { KpiCell, KpiStrip, Pill } from "../design/ui";
import { day, int, time } from "../lib/format";

/** 数据的五个分页。 */
export function DataTabs() {
  const { pathname } = useLocation();
  const items = [
    { key: "tables", href: "/data", label: "数据集", on: pathname === "/data" },
    { key: "versions", href: "/data/versions", label: "版本", on: pathname === "/data/versions" },
    { key: "checks", href: "/data/checks", label: "检查", on: pathname === "/data/checks" },
    { key: "review", href: "/data/review", label: "复核", on: pathname === "/data/review" },
    { key: "security", href: "/data/securities", label: "单只证券", on: pathname.startsWith("/data/securities") },
  ];
  return (
    <PageSection pad="flush">
      <TabStrip items={items} />
    </PageSection>
  );
}

export function DataHead({ lede }: { lede: string }) {
  return (
    <>
      <PageHead title="数据" lede={lede} />
      <DataTabs />
      <PageSection pad="flush">
        <BlockedCard />
      </PageSection>
    </>
  );
}

export default function Data() {
  const versions = useLocation().pathname.endsWith("/versions");
  return (
    <>
      <DataHead lede="数据的当前版本、各表覆盖的日期和检查结果" />
      <PageSection pad="bottom">{versions ? <VersionList /> : <TableList />}</PageSection>
    </>
  );
}

/** 每个交易日都该有一行的表："到"比最近交易日旧就是落后了，标琥珀。 */
const DAILY = new Set(["calendar", "prices_daily", "market_cap", "fx_daily"]);
/** 其余的表按事件记录（财报、代码变更、拆股……）："到"是最近一次事件的日子，旧一点是正常的。 */
const NOTES: Record<string, string> = {
  estimates: "分析师预期的快照：每次更新整张换掉，只有最新一天",
  features: "因子表：评级日（月度网格和最近的每日网格）",
};
const EVENT_NOTE = "按事件记录：到 = 最近一次事件的日子";

function TableList() {
  const q = useApi<Tables>("/data/tables");
  const checks = useApi<Checks>("/data/checks");
  return (
    <Load q={q} what="数据集">
      {(d) => {
        const latest = d.tables.find((t) => t.name === "calendar")?.max_date ?? null;
        const rows = d.tables.reduce((s, t) => s + t.rows, 0);
        const failed = checks.data?.checks.filter((c) => !c.ok) ?? [];
        const blocked = failed.filter((c) => c.level === "block").length;
        return (
          <div className="cx-stack">
            <KpiStrip columns={5}>
              <KpiCell label="当前版本" value={<span title={d.version}>…{d.version.slice(-6)}</span>} sub={d.version.slice(0, 16)} />
              <KpiCell label="提交时间" value={time(d.created_at, false)} sub={day(d.created_at)} />
              <KpiCell label="表" value={int(d.tables.length)} sub={`最近交易日 ${latest ?? "—"}`} />
              <KpiCell label="总行数" value={int(rows)} />
              <KpiCell
                label="检查"
                value={checks.data?.day ? (failed.length ? `${failed.length} 项没过` : "全部通过") : "—"}
                tone={blocked ? "down" : failed.length ? undefined : checks.data?.day ? "up" : "muted"}
                sub={checks.data?.day ? <Link to="/data/checks" className="c-accent-ink">{checks.data.day} 的检查 →</Link> : "还没有检查结果"}
              />
            </KpiStrip>
            <DataTable
              rows={d.tables}
              rowKey={(t) => t.name}
              sort={{ key: "rows", desc: true }}
              cols={[
                { key: "name", title: "表", width: 140, render: (t) => <span className="num">{t.name}</span> },
                { key: "rows", title: "行数", num: true, width: 110, render: (t) => int(t.rows) },
                { key: "min_date", title: "从", num: true, width: 110, render: (t) => t.min_date ?? "—" },
                {
                  key: "max_date",
                  title: "到",
                  num: true,
                  width: 110,
                  render: (t) => {
                    const stale = !!(latest && t.max_date && t.max_date < latest && DAILY.has(t.name));
                    return <span className={stale ? "c-warn" : undefined} title={stale ? `比最近交易日 ${latest} 旧` : undefined}>{t.max_date ?? "—"}</span>;
                  },
                },
                { key: "files", title: "文件", num: true, width: 64 },
                { key: "changed_at", title: "最后改动", num: true, width: 150, render: (t) => time(t.changed_at) },
                { key: "note", title: "说明", sort: false, wrap: true, color: "var(--muted)", render: (t) => NOTES[t.name] ?? (DAILY.has(t.name) || !t.max_date ? "" : EVENT_NOTE) },
              ]}
            />
          </div>
        );
      }}
    </Load>
  );
}

function VersionList() {
  const q = useApi<Versions>("/data/versions?limit=200");
  return (
    <Load q={q} what="版本">
      {(d) => (
        <DataTable
          rows={d.versions}
          rowKey={(v) => v.version}
          cols={[
            { key: "created_at", title: "提交时间（美东）", width: 150, render: (v) => <span className="num">{time(v.created_at)}</span> },
            {
              key: "version",
              title: "版本",
              width: 260,
              render: (v) => (
                <span className="cx-inline">
                  <span className="num">{v.version}</span>
                  {v.current && <Pill tone="up">当前</Pill>}
                </span>
              ),
            },
            { key: "note", title: "说明", wrap: true },
            { key: "parent", title: "上一个", render: (v) => <span className="num">{v.parent ?? "—"}</span>, color: "var(--muted)" },
          ]}
        />
      )}
    </Load>
  );
}
