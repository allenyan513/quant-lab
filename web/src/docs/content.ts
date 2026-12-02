/** The docs pages: every Markdown file under docs/ in the repo, bundled into the docs chunk at build time (2026-12-02).
 *
 *   docs/index.md                        /docs                           Introduction
 *   docs/tutorials/3-first-strategy.md   /docs/tutorials/first-strategy  the number orders the left nav, the rest is the address
 *   docs/how-it-works/<n>-<name>.md      /docs/how-it-works/<name>
 *   docs/reference/<name>.md             /docs/reference/<name>
 *
 * A page's title is its first "# " heading. The Markdown is the only copy of the text: GitHub shows the same files.
 * tests/test_docs.py checks that every path, command and link a page names still exists. */

const RAW = import.meta.glob("../../../docs/**/*.md", { query: "?raw", import: "default", eager: true }) as Record<string, string>;

export interface Heading {
  id: string;
  text: string;
}

export interface DocPage {
  /** the address under /docs ("" for the introduction) */
  slug: string;
  /** the file in the repo, e.g. docs/tutorials/3-first-strategy.md */
  source: string;
  section: SectionKey;
  order: number;
  title: string;
  markdown: string;
  headings: Heading[];
  /** plain text, lower case, for search */
  text: string;
}

export type SectionKey = "start" | "tutorials" | "how-it-works" | "reference";

export const SECTIONS: { key: SectionKey; label: string }[] = [
  { key: "start", label: "Start" },
  { key: "tutorials", label: "Tutorials" },
  { key: "how-it-works", label: "How it works" },
  { key: "reference", label: "Reference" },
];

/** The id a heading gets, the same rule GitHub uses closely enough: lower case, words joined by "-". */
export function headingId(text: string): string {
  return text
    .toLowerCase()
    .replace(/`/g, "")
    .replace(/[^a-z0-9_\s-]/g, "")
    .trim()
    .replace(/\s+/g, "-");
}

/** Strip the step number ("3. Run it" -> "Run it") the way the page shows it. */
export const stepOf = (text: string): { n: string | null; rest: string } => {
  const m = /^(\d+)\.\s+(.*)$/.exec(text);
  return m ? { n: m[1], rest: m[2] } : { n: null, rest: text };
};

function parse(path: string, markdown: string): DocPage {
  const source = path.replace(/^(\.\.\/)+/, "");
  const rel = source.replace(/^docs\//, "").replace(/\.md$/, "");
  const parts = rel.split("/");
  const file = parts.pop() ?? "";
  const m = /^(\d+)-(.*)$/.exec(file);
  const order = m ? Number(m[1]) : 0;
  const name = m ? m[2] : file;
  const section = (parts[0] ?? "start") as SectionKey;
  const slug = rel === "index" ? "" : [...parts, name].join("/");
  const lines = markdown.split("\n");
  let fenced = false;
  let title = name;
  const headings: Heading[] = [];
  for (const line of lines) {
    if (line.startsWith("```")) fenced = !fenced;
    if (fenced) continue;
    if (line.startsWith("# ") && title === name) title = line.slice(2).trim();
    if (line.startsWith("## ")) {
      const text = line.slice(3).trim();
      headings.push({ id: headingId(stepOf(text).rest), text });
    }
  }
  return { slug, source, section, order, title, markdown, headings, text: markdown.toLowerCase() };
}

const rank = (k: SectionKey) => SECTIONS.findIndex((s) => s.key === k);

export const PAGES: DocPage[] = Object.entries(RAW)
  .map(([path, md]) => parse(path, md))
  .sort((a, b) => rank(a.section) - rank(b.section) || a.order - b.order || a.title.localeCompare(b.title));

export const pageBySlug = (slug: string) => PAGES.find((p) => p.slug === slug.replace(/^\/+|\/+$/g, ""));

/** The page a repo path like "docs/how-it-works/3-point-in-time.md" belongs to. */
export const pageBySource = (source: string) => PAGES.find((p) => p.source === source);

/** Resolve a link written in a page's Markdown ("../how-it-works/3-point-in-time.md#the-rule") to a docs address, or null when it
 *  is not a docs page (a repo file: the page shows it as plain text, since the repo is private). */
export function resolveLink(from: DocPage, href: string): string | null {
  const [path, hash] = href.split("#");
  if (!path) return hash ? `#${hash}` : null;
  if (!path.endsWith(".md")) return null;
  const base = from.source.split("/").slice(0, -1);
  for (const seg of path.split("/")) {
    if (seg === "..") base.pop();
    else if (seg !== ".") base.push(seg);
  }
  const target = pageBySource(base.join("/"));
  if (!target) return null;
  return `/docs${target.slug ? `/${target.slug}` : ""}${hash ? `#${hash}` : ""}`;
}

/** Pages matching a search: every word must appear in the page; the first heading that holds the first word is where it opens. */
export function search(query: string): { page: DocPage; heading: Heading | null }[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return [];
  return PAGES.filter((p) => words.every((w) => p.text.includes(w) || p.title.toLowerCase().includes(w)))
    .map((page) => ({ page, heading: page.headings.find((h) => h.text.toLowerCase().includes(words[0])) ?? null }))
    .sort((a, b) => Number(b.page.title.toLowerCase().includes(words[0])) - Number(a.page.title.toLowerCase().includes(words[0])));
}
