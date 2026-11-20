/** 数据：数据集目录和数据版本。检查、复核、单只证券在各自的页里（同一组分页）。 */
import { useLocation } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Tables, Versions } from "../api/types";
import { DataTable, Load } from "../components/console";
import { PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { Pill } from "../design/ui";
import { int, time } from "../lib/format";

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
    </>
  );
}

export default function Data() {
  const versions = useLocation().pathname.endsWith("/versions");
  return (
    <>
      <DataHead lede="数据仓库（Parquet + 清单）的当前版本；只读" />
      <PageSection pad="bottom">{versions ? <VersionList /> : <TableList />}</PageSection>
    </>
  );
}

function TableList() {
  const q = useApi<Tables>("/data/tables");
  return (
    <Load q={q} what="数据集">
      {(d) => (
        <div className="cx-stack-sm">
          <p className="ui-meta">
            当前版本 <span className="num">{d.version}</span> · 提交于 <span className="num">{time(d.created_at)}</span>
          </p>
          <DataTable
            rows={d.tables}
            rowKey={(t) => t.name}
            sort={{ key: "layer" }}
            cols={[
              { key: "name", title: "表", render: (t) => <span className="num">{t.name}</span> },
              { key: "layer", title: "层", color: "var(--muted)" },
              { key: "rows", title: "行数", num: true, render: (t) => int(t.rows) },
              { key: "min_date", title: "从", num: true, render: (t) => t.min_date ?? "—" },
              { key: "max_date", title: "到", num: true, render: (t) => t.max_date ?? "—" },
              { key: "files", title: "文件数", num: true },
              { key: "changed_at", title: "最后一次改动", num: true, render: (t) => time(t.changed_at) },
            ]}
          />
        </div>
      )}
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
            { key: "created_at", title: "提交时间（美东）", render: (v) => <span className="num">{time(v.created_at)}</span> },
            {
              key: "version",
              title: "版本",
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
