/** 数据：数据集目录和数据版本。检查、复核、单只证券在各自的页里（同一组标签页）。 */
import { useLocation } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Tables, Versions } from "../api/types";
import { Table } from "../components/Table";
import { Load } from "../components/states";
import { PageHead, Pill, Tabs } from "../components/ui";
import { int, time } from "../lib/format";

export const DATA_TABS = [
  { to: "/data", label: "数据集" },
  { to: "/data/versions", label: "版本" },
  { to: "/data/checks", label: "检查" },
  { to: "/data/review", label: "复核" },
  { to: "/data/securities", label: "单只证券", end: false },
];

export default function Data() {
  const versions = useLocation().pathname.endsWith("/versions");
  return (
    <>
      <PageHead title="数据" sub="数据仓库（Parquet + 清单）的当前版本；只读" />
      <Tabs items={DATA_TABS} />
      {versions ? <VersionList /> : <TableList />}
    </>
  );
}

function TableList() {
  const q = useApi<Tables>("/data/tables");
  return (
    <Load q={q} rows={10}>
      {(d) => (
        <div className="stack">
          <div className="meta">
            当前版本 <span className="num">{d.version}</span> · 提交于 {time(d.created_at)}
          </div>
          <div className="panel flush">
            <Table
              rows={d.tables}
              rowKey={(t) => t.name}
              sort={{ key: "layer" }}
              cols={[
                { key: "name", title: "表", render: (t) => <code>{t.name}</code> },
                { key: "layer", title: "层" },
                { key: "rows", title: "行数", num: true, render: (t) => int(t.rows) },
                { key: "min_date", title: "从", render: (t) => <span className="num">{t.min_date ?? "—"}</span> },
                { key: "max_date", title: "到", render: (t) => <span className="num">{t.max_date ?? "—"}</span> },
                { key: "files", title: "文件数", num: true },
                { key: "changed_at", title: "最后一次改动", render: (t) => <span className="num">{time(t.changed_at)}</span> },
              ]}
            />
          </div>
        </div>
      )}
    </Load>
  );
}

function VersionList() {
  const q = useApi<Versions>("/data/versions?limit=200");
  return (
    <Load q={q}>
      {(d) => (
        <div className="panel flush">
          <Table
            rows={d.versions}
            rowKey={(v) => v.version}
            cols={[
              { key: "created_at", title: "提交时间（美东）", render: (v) => <span className="num">{time(v.created_at)}</span> },
              {
                key: "version",
                title: "版本",
                render: (v) => (
                  <span className="inline">
                    <span className="num">{v.version}</span>
                    {v.current && <Pill cls="ok">当前</Pill>}
                  </span>
                ),
              },
              { key: "note", title: "说明", className: "wrap" },
              { key: "parent", title: "上一个", render: (v) => <span className="num meta">{v.parent ?? "—"}</span> },
            ]}
          />
        </div>
      )}
    </Load>
  );
}
