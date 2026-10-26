import { useState } from "react";
import Markdown from "react-markdown";
import { Link } from "react-router-dom";
import remarkGfm from "remark-gfm";
import { api, type NoteStage } from "@/api";
import { PageHead, Waiting } from "@/components/page";
import { Panel, PanelHead, Pill } from "@/design/ui";
import { useApi } from "@/lib/use-api";

/** Markdown as the notes write it: GitHub tables, links open on GitHub. */
function Md({ children }: { children: string }) {
  return (
    <div className="lab-md">
      <Markdown remarkPlugins={[remarkGfm]} components={{ a: ({ href, children: c }) => <a href={href} target="_blank" rel="noreferrer">{c}</a> }}>
        {children}
      </Markdown>
    </div>
  );
}

/** 研究记录: P0-P14 from research/README.md and docs/research-notes.md. */
export function NotesPage() {
  const { data, error } = useApi(api.notes);
  if (!data) return <Waiting title="研究记录" error={error} />;
  const phases = [...new Set(data.stages.map((s) => s.stage))];
  return (
    <>
      <PageHead
        title="研究记录"
        sub={
          <>
            P0–P14 每个阶段做了什么、得出了什么。内容直接读 <span className="num">{data.sources.join("、")}</span>：改那两个文件，这页就跟着变。
          </>
        }
      />
      <nav className="lab-chips lab-chips-bare" aria-label="跳到阶段">
        {data.stages.map((s) => (
          <a key={s.id} className="chip num" href={`#${s.id}`}>
            {s.id}
          </a>
        ))}
      </nav>
      {phases.map((phase) => (
        <section key={phase} className="lab-steps" aria-label={phase}>
          <h2 className="lab-h2">{phase}</h2>
          <div className="lab-timeline">
            {data.stages
              .filter((s) => s.stage === phase)
              .map((s) => (
                <StageCard key={s.id} s={s} />
              ))}
          </div>
          {phase.startsWith("一") && data.summaries["阶段一总结（P0–P5）"] && (
            <Panel>
              <PanelHead title="阶段一总结（P0–P5）" />
              <Md>{data.summaries["阶段一总结（P0–P5）"]}</Md>
            </Panel>
          )}
        </section>
      ))}
    </>
  );
}

function StageCard({ s }: { s: NoteStage }) {
  const [open, setOpen] = useState(false);
  const done = s.status.includes("✅");
  return (
    <div className="lab-stage">
      <span id={s.id} className="lab-anchor" />
      <Panel flush>
        <PanelHead
          title={
            <>
              <span className="num">{s.id}</span> {s.what}
            </>
          }
        >
          <Pill tone={done ? "up" : "warn"}>{done ? "完成" : s.status}</Pill>
        </PanelHead>
        <div className="lab-stage-body">
          <p className="ui-meta">
            核心概念：{s.concept}
            {s.data && <> · 数据：{s.data}</>}
            {" · "}
            代码：
            {s.folder_url ? (
              <a className="c-accent num" href={s.folder_url} target="_blank" rel="noreferrer">
                research/{s.folder}
              </a>
            ) : (
              <span className="num">{s.folder}</span>
            )}
          </p>
          {s.outline.length > 0 && (
            <ol className="lab-outline">
              {s.outline.map((o, i) => (
                <li key={i}>{o}</li>
              ))}
            </ol>
          )}
          {(s.pages.length > 0 || s.body) && (
            <div className="lab-form-row">
              {s.pages.map((p) => (
                <Link key={p.to} className="chip" to={p.to}>
                  {p.label} →
                </Link>
              ))}
              {s.body && (
                <button type="button" className="chip" aria-pressed={open} onClick={() => setOpen(!open)}>
                  {open ? "收起全文" : "看全文"}
                </button>
              )}
            </div>
          )}
          {!s.body && <p className="ui-meta">还没有写进 docs/research-notes.md；设计见 docs/framework-design.md</p>}
        </div>
        {open && s.body && (
          <div className="lab-stage-full">
            <Md>{s.body}</Md>
          </div>
        )}
      </Panel>
    </div>
  );
}
