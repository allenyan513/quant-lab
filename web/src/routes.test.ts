import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

/** The addresses in routes.tsx, read from its source (the web tests have no DOM to render it). */
const paths = [...readFileSync(new URL("./routes.tsx", import.meta.url), "utf8").matchAll(/<Route path="([^"]+)"/g)].map((m) => m[1]);

describe("dashboard addresses", () => {
  it("each address is declared once: a second route with the same path is never reached", () => {
    expect(paths.filter((p, i) => paths.indexOf(p) !== i)).toEqual([]);
  });

  it("old addresses still lead somewhere (2026-12-01: a bulk rename once turned the /factors redirect into a second /features)", () => {
    expect(paths).toEqual(expect.arrayContaining(["/features", "/studies", "/factors", "/research", "/overview", "/runs/*", "/daily/*"]));
  });
});
