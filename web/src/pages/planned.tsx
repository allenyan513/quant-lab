import { Panel } from "@/design/ui";

/** A page that is in the plan but not built yet: what it will show and where it is tracked. */
export function Planned({ label, stage, issue }: { label: string; stage: number | null; issue: number | null }) {
  return (
    <>
      <header className="lab-head">
        <h1>{label}</h1>
        {stage && <p>阶段 {stage} 做（docs/web-design.md 第 6 节）</p>}
      </header>
      <Panel>
        {issue ? (
          <p>
            还没做。进度见{" "}
            <a className="c-accent" href={`https://github.com/allenyan513/quant-lab/issues/${issue}`} target="_blank" rel="noreferrer">
              #{issue}
            </a>
            。
          </p>
        ) : (
          <p>没有这个页面。</p>
        )}
      </Panel>
    </>
  );
}
