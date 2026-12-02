/** The docs loader (content.ts): every Markdown file under docs/ becomes a page at a stable address. tests/test_docs.py checks the text itself. */
import { describe, expect, it } from "vitest";
import { PAGES, headingId, pageBySlug, resolveLink, search, stepOf } from "./content";

describe("docs pages", () => {
  it("loads docs/ with the introduction first and one address per page", () => {
    expect(PAGES[0].slug).toBe("");
    expect(PAGES[0].source).toBe("docs/index.md");
    const slugs = PAGES.map((p) => p.slug);
    expect(new Set(slugs).size).toBe(slugs.length);
    expect(pageBySlug("tutorials/first-strategy")?.source).toBe("docs/tutorials/3-first-strategy.md");
    expect(pageBySlug("/how-it-works/point-in-time/")?.title).toBe("Point in time");
  });

  it("every page has a title of its own and the ordered sections are numbered", () => {
    for (const p of PAGES) {
      expect(p.title, p.source).not.toBe("");
      if (p.section === "tutorials" || p.section === "how-it-works") expect(p.order, p.source).toBeGreaterThan(0);
    }
  });

  it("headings: the step number is dropped from the id, like GitHub drops punctuation", () => {
    expect(stepOf("3. Write main.py")).toEqual({ n: "3", rest: "Write main.py" });
    expect(headingId("Write main.py")).toBe("write-mainpy");
    expect(headingId("What `as_of` means")).toBe("what-as_of-means");
    expect(pageBySlug("tutorials/first-strategy")?.headings[0].id).toBe("create-the-strategy-folder");
  });

  it("links between pages become /docs addresses; repo files stay plain text", () => {
    const from = pageBySlug("tutorials/first-strategy")!;
    expect(resolveLink(from, "../how-it-works/3-point-in-time.md#the-rule")).toBe("/docs/how-it-works/point-in-time#the-rule");
    expect(resolveLink(from, "../index.md")).toBe("/docs");
    expect(resolveLink(from, "#run-the-backtest")).toBe("#run-the-backtest");
    expect(resolveLink(from, "../../quantlab/data/portal.py")).toBeNull();
  });

  it("search finds a page by a word in its text and opens at the heading that has it", () => {
    const hits = search("visible_through");
    expect(hits.map((h) => h.page.slug)).toContain("how-it-works/point-in-time");
    expect(search("   ")).toEqual([]);
  });
});
