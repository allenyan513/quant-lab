/**
 * The console's design rules, written as tests (following quant-trading's services/web/src/design-system.test.ts, commit c1f7bab4, adapted for the console).
 *
 * Why tests and not docs: a rule written in a doc gets broken again by the next person (including the next Claude session) who is in a hurry to write a page.
 *
 * Rules (CLAUDE.md: "UI uses only web/src/design/"):
 *   1. Light only: no prefers-color-scheme: dark anywhere, and --bg must be a light color.
 *   2. No hex colors in pages, components, charts or lib: colors are defined only in :root of src/design/terminal.css, elsewhere use var(--...).
 *   3. No hand-written centered containers (margin "0 auto" plus a fixed maxWidth): use <PageSection>.
 *   4. No clamp(): not in padding (page margin is var(--page-gutter)) and not in font sizes (font sizes are --fs-*).
 *   5. No token definitions (--name: value) outside src/design/: the console does not invent its own design spec.
 *   6. Tokens have only two widths (--w-page, --w-measure), --w-page >= 1440, --w-measure <= 800 (Terminal's full-width rule).
 *
 * Scope: all .ts, .tsx, .css under src/ except design/ (test files excluded). design/ is copied as is from quant-trading,
 * and is covered by the same test over there.
 */
import { readFileSync, readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";

const src = dirname(fileURLToPath(import.meta.url));
const read = (rel: string) => readFileSync(join(src, rel), "utf8");

const SCANNED = (readdirSync(src, { recursive: true }) as string[])
  .map((f) => f.split("\\").join("/"))
  .filter((rel) => /\.(tsx?|css)$/.test(rel) && !rel.endsWith(".test.ts") && !rel.endsWith(".test.tsx"))
  .filter((rel) => !rel.startsWith("design/"))
  .sort();

/** Strip comments (explanations may mention colors and the rules themselves). */
const code = (text: string) => text.replace(/\/\*[\s\S]*?\*\//g, "").replace(/^\s*\/\/.*$/gm, "");

/** The text of each { ... } itself (nested braces cut out), and the line number it starts on. Same as the function of the same name in quant-trading. */
function objectsOf(source: string): { line: number; own: string }[] {
  const out: { line: number; own: string }[] = [];
  const stack: { line: number; own: string[] }[] = [];
  let line = 1;
  for (const ch of source) {
    if (ch === "\n") line++;
    if (ch === "{") stack.push({ line, own: [] });
    else if (ch === "}") {
      const obj = stack.pop();
      if (obj) out.push({ line: obj.line, own: obj.own.join("") });
    } else stack.at(-1)?.own.push(ch);
  }
  return out;
}

const HEX = /#[0-9a-fA-F]{3}(?:[0-9a-fA-F]{3})?(?:[0-9a-fA-F]{2})?\b/;
const CENTRED = /\bmargin(?:Inline)?\s*:\s*["'`](?:auto|[^"'`\s]+\s+auto(?:\s+[^"'`\s]+)?|[^"'`\s]+\s+auto\s+[^"'`\s]+\s+auto)["'`]/;
const LITERAL_MAX_WIDTH = /\bmaxWidth\s*:\s*["'`]?\s*\d/;
const isCentredContainer = (own: string) => CENTRED.test(own) && LITERAL_MAX_WIDTH.test(own);
const TOKEN_DEF = /(?:^|[;{\s])--[a-z0-9-]+\s*:/m;

function hits(test: (text: string) => RegExpMatchArray | null | boolean, files = SCANNED): string[] {
  return files.flatMap((rel) =>
    code(read(rel))
      .split("\n")
      .map((l, i) => (test(l) ? `${rel}:L${i + 1}: ${l.trim().slice(0, 120)}` : null))
      .filter((x): x is string => x !== null),
  );
}

describe("what is scanned", () => {
  it("pages, console components, charts, lib and css; not design/", () => {
    for (const rel of ["pages/Overview.tsx", "components/console.tsx", "components/console.css", "components/shell.tsx", "charts/index.tsx", "lib/status.ts", "App.tsx"]) {
      expect(SCANNED, rel).toContain(rel);
    }
    expect(SCANNED.filter((rel) => rel.startsWith("design/"))).toEqual([]);
  });

  it("the matchers catch what they should", () => {
    expect(HEX.test('color: "#1c5cab"')).toBe(true);
    expect(HEX.test("background: #fff;")).toBe(true);
    expect(HEX.test('color: "var(--up)"')).toBe(false);
    expect(HEX.test("issue #123")).toBe(true); // so explanations must go in comments
    expect(objectsOf(`{ maxWidth: 520, margin: "0 auto" }`).some((o) => isCentredContainer(o.own))).toBe(true);
    expect(objectsOf(`{ maxWidth: "var(--w-measure)", margin: "0 auto" }`).some((o) => isCentredContainer(o.own))).toBe(false);
    expect(TOKEN_DEF.test(":root { --bg: white; }")).toBe(true);
    expect(TOKEN_DEF.test("color: var(--bg);")).toBe(false);
  });
});

describe("the console uses Terminal only", () => {
  it("light only: no dark theme", () => {
    const found = hits((l) => /prefers-color-scheme\s*:\s*dark/.test(l), [...SCANNED, "design/terminal.css"]);
    expect(found, `Terminal is light only; don't add a dark theme:\n${found.join("\n")}`).toEqual([]);
    const bg = /--bg:\s*#([0-9a-f]{6})/i.exec(read("design/terminal.css"))?.[1] ?? "";
    expect(parseInt(bg.slice(0, 2), 16)).toBeGreaterThan(0xc0);
  });

  it("no hex colors in pages, tokens only", () => {
    const found = hits((l) => HEX.test(l));
    expect(found, `Use var(--…) for colors (tokens in src/design/terminal.css):\n${found.join("\n")}`).toEqual([]);
  });

  it("no hand-written centered containers; use <PageSection>", () => {
    const found = SCANNED.flatMap((rel) =>
      objectsOf(read(rel))
        .filter((o) => isCentredContainer(o.own))
        .map((o) => `${rel}:L${o.line}`),
    );
    expect(found, `Use <PageSection> instead of a fixed-width centered container:\n${found.join("\n")}`).toEqual([]);
  });

  it("no clamp()", () => {
    const found = hits((l) => /clamp\(/.test(l));
    expect(found, `Use var(--page-gutter) for margins and --fs-* for font sizes:\n${found.join("\n")}`).toEqual([]);
  });

  it("no tokens defined outside design/", () => {
    const found = hits((l) => TOKEN_DEF.test(l), SCANNED.filter((rel) => rel.endsWith(".css")));
    expect(found, `Tokens live only in :root of src/design/terminal.css:\n${found.join("\n")}`).toEqual([]);
  });
});

describe("Terminal tokens", () => {
  const css = read("design/terminal.css");

  it.each(["--w-page", "--w-measure", "--page-gutter", "--page-top", "--page-bottom", "--fs-h1", "--fs-h2", "--fs-body", "--fs-meta", "--appbar-h"])("terminal.css defines %s", (t) => {
    expect(css).toContain(`${t}:`);
  });

  it("only two widths: full width on desktop, one reading width for text", () => {
    expect([...css.matchAll(/--w-[a-z-]+:/g)].map((m) => m[0]).sort()).toEqual(["--w-measure:", "--w-page:"]);
    const px = (name: string) => Number(new RegExp(`${name}:\\s*(\\d+)px`).exec(css)?.[1]);
    expect(px("--w-page")).toBeGreaterThanOrEqual(1440);
    expect(px("--w-measure")).toBeLessThanOrEqual(800);
  });

  it("every file in design/ names its source and quant-trading commit in its header", () => {
    for (const rel of ["design/terminal.css", "design/side-nav.css", "design/ui.tsx", "design/public-chrome.tsx", "design/tool-ui.tsx", "design/grade-badge.tsx"]) {
      const head = read(rel).slice(0, 400);
      expect(head, rel).toContain("quant-trading");
      expect(head, rel).toContain("c1f7bab4");
    }
  });
});
