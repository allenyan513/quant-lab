import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { Panel } from "@/design/ui";

/** A page's title block: an optional way back, the title, one line under it. */
export function PageHead({ title, sub, back, children }: { title: ReactNode; sub?: ReactNode; back?: { to: string; label: string }; children?: ReactNode }) {
  return (
    <header className="lab-head">
      {back && (
        <Link to={back.to} className="lab-back">
          ← {back.label}
        </Link>
      )}
      <div className="lab-head-row">
        <h1>{title}</h1>
        {children}
      </div>
      {sub && <p>{sub}</p>}
    </header>
  );
}

/** What a page shows while its api call is out, or when it failed. */
export function Waiting({ title, error, what }: { title: ReactNode; error?: string; what?: string }) {
  return (
    <>
      <PageHead title={title} sub={error ? undefined : `读取${what ?? "数据"}…`} />
      {error && (
        <Panel>
          <p className="c-down">{error}</p>
          <p className="ui-meta">api 是 python -m qf web（开发时 python -m qf web --dev）。</p>
        </Panel>
      )}
    </>
  );
}

/** Source code, as written in the file. */
export function Code({ children }: { children: string }) {
  return <pre className="lab-code num">{children}</pre>;
}
