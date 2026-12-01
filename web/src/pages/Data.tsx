/** Data: dataset catalog and data versions. Checks, review and single security are on their own pages (same set of tabs). */
import type { ReactNode } from "react";
import { Link, useLocation } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Checks, Tables, Versions } from "../api/types";
import { BlockedCard } from "../components/BlockedCard";
import { DataTable, Load } from "../components/console";
import { PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { KpiCell, KpiStrip, Pill } from "../design/ui";
import { day, int, time } from "../lib/format";

/** The five tabs of data. */
export function DataTabs() {
  const { pathname } = useLocation();
  const items = [
    { key: "tables", href: "/data", label: "Datasets", on: pathname === "/data" },
    { key: "versions", href: "/data/versions", label: "Versions", on: pathname === "/data/versions" },
    { key: "checks", href: "/data/checks", label: "Checks", on: pathname === "/data/checks" },
    { key: "review", href: "/data/review", label: "Review", on: pathname === "/data/review" },
    { key: "security", href: "/data/securities", label: "Security", on: pathname.startsWith("/data/securities") },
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
      <PageHead title="Data" lede={lede} />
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
      <DataHead lede="The current data version, the dates each table covers, and check results" />
      <PageSection pad="bottom">{versions ? <VersionList /> : <TableList />}</PageSection>
    </>
  );
}

/** Tables that should have a row every trading day: if "to" is older than the latest trading day it is behind, shown in amber. */
const DAILY = new Set(["calendar", "prices_daily", "market_cap", "fx_daily"]);
/** Other tables are recorded by event (earnings, ticker changes, splits...): "to" is the day of the latest event, and being a bit old is normal. */
const NOTES: Record<string, ReactNode> = {
  estimates: "Snapshot of analyst estimates: replaced whole on every update, latest day only",
  features: (
    <>
      Feature values: one row per stock and scoring day (monthly grid plus the recent daily grid), one column per feature.{" "}
      <Link to="/features" className="c-accent-ink">
        What each feature is →
      </Link>
    </>
  ),
};
const EVENT_NOTE = "Event-based: To = date of the latest event";

function TableList() {
  const q = useApi<Tables>("/data/tables");
  const checks = useApi<Checks>("/data/checks");
  return (
    <Load q={q} what="datasets">
      {(d) => {
        const latest = d.tables.find((t) => t.name === "calendar")?.max_date ?? null;
        const rows = d.tables.reduce((s, t) => s + t.rows, 0);
        const failed = checks.data?.checks.filter((c) => !c.ok) ?? [];
        const blocked = failed.filter((c) => c.level === "block").length;
        return (
          <div className="cx-stack">
            <KpiStrip columns={5}>
              <KpiCell label="Current version" value={<span title={d.version}>…{d.version.slice(-6)}</span>} sub={d.version.slice(0, 16)} />
              <KpiCell label="Committed" value={time(d.created_at, false)} sub={day(d.created_at)} />
              <KpiCell label="Tables" value={int(d.tables.length)} sub={`Latest trading day ${latest ?? "—"}`} />
              <KpiCell label="Total rows" value={int(rows)} />
              <KpiCell
                label="Checks"
                value={checks.data?.day ? (failed.length ? `${failed.length} failed` : "All passed") : "—"}
                tone={blocked ? "down" : failed.length ? undefined : checks.data?.day ? "up" : "muted"}
                sub={checks.data?.day ? <Link to="/data/checks" className="c-accent-ink">Checks for {checks.data.day} →</Link> : "No check results yet"}
              />
            </KpiStrip>
            <DataTable
              rows={d.tables}
              rowKey={(t) => t.name}
              sort={{ key: "rows", desc: true }}
              cols={[
                { key: "name", title: "Table", width: 140, render: (t) => <span className="num">{t.name}</span> },
                { key: "rows", title: "Rows", num: true, width: 110, render: (t) => int(t.rows) },
                { key: "min_date", title: "From", num: true, width: 110, render: (t) => t.min_date ?? "—" },
                {
                  key: "max_date",
                  title: "To",
                  num: true,
                  width: 110,
                  render: (t) => {
                    const stale = !!(latest && t.max_date && t.max_date < latest && DAILY.has(t.name));
                    return <span className={stale ? "c-warn" : undefined} title={stale ? `Older than the latest trading day ${latest}` : undefined}>{t.max_date ?? "—"}</span>;
                  },
                },
                { key: "files", title: "Files", num: true, width: 64 },
                { key: "changed_at", title: "Last changed", num: true, width: 150, render: (t) => time(t.changed_at) },
                { key: "note", title: "Note", sort: false, wrap: true, color: "var(--muted)", render: (t) => NOTES[t.name] ?? (DAILY.has(t.name) || !t.max_date ? "" : EVENT_NOTE) },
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
    <Load q={q} what="versions">
      {(d) => (
        <DataTable
          rows={d.versions}
          rowKey={(v) => v.version}
          cols={[
            { key: "created_at", title: "Committed (ET)", width: 150, render: (v) => <span className="num">{time(v.created_at)}</span> },
            {
              key: "version",
              title: "Version",
              width: 260,
              render: (v) => (
                <span className="cx-inline">
                  <span className="num">{v.version}</span>
                  {v.current && <Pill tone="up">Current</Pill>}
                </span>
              ),
            },
            { key: "note", title: "Note", wrap: true },
            { key: "parent", title: "Parent", render: (v) => <span className="num">{v.parent ?? "—"}</span>, color: "var(--muted)" },
          ]}
        />
      )}
    </Load>
  );
}
