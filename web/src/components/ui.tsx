/** 小组件：档位标签、状态点、数字卡片、页头、标签页。 */
import type { ReactNode } from "react";
import { NavLink } from "react-router-dom";
import { gradeColor, gradeInk, productState, runState } from "../lib/grades";

export function GradeTag({ grade }: { grade: string | null | undefined }) {
  if (!grade) return <span className="grade none">—</span>;
  return (
    <span className="grade" style={{ background: gradeColor(grade), color: gradeInk(grade) }}>
      {grade}
    </span>
  );
}

export function Pill({ cls = "", children, title }: { cls?: string; children: ReactNode; title?: string }) {
  return (
    <span className={`pill ${cls}`} title={title}>
      {children}
    </span>
  );
}

/** 一次运行的状态：点加中文。 */
export function RunStatus({ status, errorKind, published }: { status: string; errorKind?: string | null; published?: boolean }) {
  const s = runState(status, errorKind, published);
  return (
    <Pill cls={s.cls}>
      <span className={`dot ${s.cls}`} />
      {s.text}
    </Pill>
  );
}

export function ProductStatus({ state }: { state: string }) {
  const s = productState(state);
  return (
    <Pill cls={s.cls}>
      <span className={`dot ${s.cls}`} />
      {s.text}
    </Pill>
  );
}

export function Pass({ ok, children }: { ok: boolean | null | undefined; children?: ReactNode }) {
  if (ok === null || ok === undefined) return <Pill>—</Pill>;
  return <Pill cls={ok ? "ok" : "bad"}>{children ?? (ok ? "过线" : "没过")}</Pill>;
}

export function Tile({ label, value, note, cls = "" }: { label: ReactNode; value: ReactNode; note?: ReactNode; cls?: string }) {
  return (
    <div className={`panel tile ${cls}`}>
      <div className="label">{label}</div>
      <div className="value">{value}</div>
      {note && <div className="note">{note}</div>}
    </div>
  );
}

export function PageHead({ title, sub, children }: { title: ReactNode; sub?: ReactNode; children?: ReactNode }) {
  return (
    <div className="page-head">
      <div>
        <h1>{title}</h1>
        {sub && <div className="sub">{sub}</div>}
      </div>
      {children && <div className="inline">{children}</div>}
    </div>
  );
}

export function Tabs({ items }: { items: { to: string; label: string; end?: boolean }[] }) {
  return (
    <nav className="tabs">
      {items.map((t) => (
        <NavLink key={t.to} to={t.to} end={t.end ?? true} className={({ isActive }) => (isActive ? "active" : "")}>
          {t.label}
        </NavLink>
      ))}
    </nav>
  );
}

export function Seg<T extends string>({ value, options, onChange }: { value: T; options: { value: T; label: string }[]; onChange: (v: T) => void }) {
  return (
    <div className="seg">
      {options.map((o) => (
        <button key={o.value} className={o.value === value ? "on" : ""} onClick={() => onChange(o.value)} type="button">
          {o.label}
        </button>
      ))}
    </div>
  );
}

/** 键值对（详情页的头部）。 */
export function KV({ items }: { items: [ReactNode, ReactNode][] }) {
  return (
    <dl className="kv">
      {items.map(([k, v], i) => (
        <div key={i} style={{ display: "contents" }}>
          <dt>{k}</dt>
          <dd>{v ?? "—"}</dd>
        </div>
      ))}
    </dl>
  );
}
