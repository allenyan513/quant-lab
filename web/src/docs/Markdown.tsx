/** One docs page's Markdown, drawn with Terminal's tokens (2026-12-02). marked only splits the text into tokens; every element
 * here is ours, so headings get ids, links to other pages become router links, and nothing from the Markdown is set as raw HTML.
 *
 *   ## 1. Run it               a numbered step: the number is drawn as a dot (tutorials)
 *   > [!NOTE] / [!TIP] / [!IMPORTANT] / [!WARNING] / [!CAUTION]    a callout (GitHub writes the same)
 *   ```python title="strategies/rsi_dip/main.py"                    a code block with a head strip and Copy
 *   ```mermaid                                                      a figure (Mermaid.tsx, loaded only when a page has one)
 *   [text](../how-it-works/3-point-in-time.md#the-rule)            a link to another page; links to repo files show as plain text
 */
import { lazy, Suspense, useState, type ReactNode } from "react";
import { marked, type Token, type Tokens } from "marked";
import { Highlight } from "prism-react-renderer";
import { Link } from "react-router-dom";
import { THEME } from "../components/CodeView";
import { headingId, resolveLink, stepOf, type DocPage } from "./content";

const Mermaid = lazy(() => import("./Mermaid"));

const CALLOUTS: Record<string, { label: string; tone: string }> = {
  NOTE: { label: "Note", tone: "note" },
  TIP: { label: "Tip", tone: "tip" },
  IMPORTANT: { label: "Rule", tone: "rule" },
  WARNING: { label: "Heads up", tone: "warn" },
  CAUTION: { label: "Careful", tone: "caution" },
};

const LANGUAGES: Record<string, string> = { python: "python", py: "python", json: "json", bash: "bash", sh: "bash", ts: "tsx", tsx: "tsx", sql: "sql", yaml: "yaml" };
const LABELS: Record<string, string> = { bash: "Terminal", sh: "Terminal", python: "Python", py: "Python", json: "JSON", text: "Output", sql: "SQL" };

export function Markdown({ page }: { page: DocPage }) {
  const tokens = marked.lexer(page.markdown);
  // the first paragraph after the title is the lede
  const h1 = tokens.findIndex((t) => t.type === "heading" && (t as Tokens.Heading).depth === 1);
  const lede = tokens.findIndex((t, i) => i > h1 && t.type !== "space");
  return <Blocks tokens={tokens} page={page} lede={tokens[lede]?.type === "paragraph" ? lede : -1} />;
}

function Blocks({ tokens, page, lede = -1 }: { tokens: Token[]; page: DocPage; lede?: number }) {
  return <>{tokens.map((t, i) => <Block key={i} token={t} page={page} lede={i === lede} />)}</>;
}

function Block({ token, page, lede }: { token: Token; page: DocPage; lede?: boolean }): ReactNode {
  switch (token.type) {
    case "heading": {
      const t = token as Tokens.Heading;
      if (t.depth === 1) return <h1 className="page-title dz-h1">{inline(t.tokens, page)}</h1>;
      const { n, rest } = stepOf(t.text);
      const id = headingId(rest);
      const body = n ? inline(marked.Lexer.lexInline(rest), page) : inline(t.tokens, page);
      if (t.depth === 2)
        return (
          <h2 id={id} className="dz-h2">
            {n && <span className="dz-step num">{n}</span>}
            <a href={`#${id}`} className="dz-anchor">{body}</a>
          </h2>
        );
      return <h3 id={id} className="dz-h3">{body}</h3>;
    }
    case "paragraph":
      return <p className={lede ? "dz-lede" : undefined}>{inline((token as Tokens.Paragraph).tokens, page)}</p>;
    case "code":
      return <Code token={token as Tokens.Code} />;
    case "blockquote":
      return <Quote token={token as Tokens.Blockquote} page={page} />;
    case "list": {
      const t = token as Tokens.List;
      const items = t.items.map((it, i) => (
        <li key={i}>
          <Blocks tokens={it.tokens.map((x) => (x.type === "text" ? ({ ...x, type: "paragraph" } as Token) : x))} page={page} />
        </li>
      ));
      return t.ordered ? <ol start={typeof t.start === "number" ? t.start : 1}>{items}</ol> : <ul>{items}</ul>;
    }
    case "table": {
      const t = token as Tokens.Table;
      return (
        <div className="dz-table x-scroll">
          <table>
            <thead>
              <tr>{t.header.map((c, i) => <th key={i} className="num ui-th">{inline(c.tokens, page)}</th>)}</tr>
            </thead>
            <tbody>
              {t.rows.map((r, i) => (
                <tr key={i}>{r.map((c, k) => <td key={k}>{inline(c.tokens, page)}</td>)}</tr>
              ))}
            </tbody>
          </table>
        </div>
      );
    }
    case "hr":
      return <hr className="dz-hr" />;
    case "text":
      return <p>{inline((token as Tokens.Text).tokens ?? [token], page)}</p>;
    default:
      return null; // space, raw html, link definitions: not drawn
  }
}

function Quote({ token, page }: { token: Tokens.Blockquote; page: DocPage }) {
  const m = /^\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)\]\s*/.exec(token.text);
  if (!m) return <blockquote className="dz-quote"><Blocks tokens={token.tokens} page={page} /></blockquote>;
  const kind = CALLOUTS[m[1]];
  const body = marked.lexer(token.text.slice(m[0].length));
  return (
    <div className={`dz-call dz-call-${kind.tone}`} role="note">
      <span className="dz-call-k num">{kind.label}</span>
      <div className="dz-call-b"><Blocks tokens={body} page={page} /></div>
    </div>
  );
}

function Code({ token }: { token: Tokens.Code }) {
  const [lang, ...rest] = (token.lang ?? "").split(/\s+/);
  if (lang === "mermaid")
    return (
      <Suspense fallback={<div className="dz-fig dz-fig-wait">Drawing the figure…</div>}>
        <Mermaid code={token.text} />
      </Suspense>
    );
  const title = /title="([^"]+)"/.exec(rest.join(" "))?.[1];
  const language = LANGUAGES[lang];
  return (
    <div className="dz-code">
      <div className="dz-code-h">
        <span className="num">{title ?? LABELS[lang] ?? (lang || "Text")}</span>
        <CopyButton text={token.text} />
      </div>
      {language ? (
        <Highlight code={token.text} language={language} theme={THEME}>
          {({ tokens, getLineProps, getTokenProps }) => (
            <pre className="dz-pre num">
              {tokens.map((line, i) => (
                <div key={i} {...getLineProps({ line })}>
                  {line.map((tk, k) => <span key={k} {...getTokenProps({ token: tk })} />)}
                </div>
              ))}
            </pre>
          )}
        </Highlight>
      ) : (
        <pre className="dz-pre num">{token.text}</pre>
      )}
    </div>
  );
}

function CopyButton({ text }: { text: string }) {
  const [done, setDone] = useState(false);
  const copy = () => {
    // a command block may carry "# ..." notes after the command; they are copied too, which a shell ignores
    void navigator.clipboard?.writeText(text).then(() => {
      setDone(true);
      setTimeout(() => setDone(false), 1500);
    });
  };
  return (
    <button type="button" className="dz-copy" onClick={copy}>
      {done ? "Copied" : "Copy"}
    </button>
  );
}

function inline(tokens: Token[] | undefined, page: DocPage): ReactNode {
  return (tokens ?? []).map((t, i) => <Inline key={i} token={t} page={page} />);
}

function Inline({ token, page }: { token: Token; page: DocPage }): ReactNode {
  switch (token.type) {
    case "text": {
      const t = token as Tokens.Text;
      return t.tokens ? inline(t.tokens, page) : decode(t.text);
    }
    case "escape":
      return (token as Tokens.Escape).text;
    case "strong":
      return <strong>{inline((token as Tokens.Strong).tokens, page)}</strong>;
    case "em":
      return <em>{inline((token as Tokens.Em).tokens, page)}</em>;
    case "del":
      return <del>{inline((token as Tokens.Del).tokens, page)}</del>;
    case "codespan":
      return <code className="dz-ic num">{decode((token as Tokens.Codespan).text)}</code>;
    case "br":
      return <br />;
    case "link": {
      const t = token as Tokens.Link;
      const body = inline(t.tokens, page);
      if (/^https?:\/\//.test(t.href)) return <a className="dz-a" href={t.href} rel="noopener">{body}</a>;
      const to = resolveLink(page, t.href);
      if (!to) return <>{body}</>;
      return to.startsWith("#") ? <a className="dz-a" href={to}>{body}</a> : <Link className="dz-a" to={to}>{body}</Link>;
    }
    default:
      return null; // images and raw html are not used in the docs
  }
}

/** marked escapes & < > " ' in text; React escapes them again, so undo marked's. */
const decode = (s: string) => s.replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&#39;/g, "'").replace(/&amp;/g, "&");
