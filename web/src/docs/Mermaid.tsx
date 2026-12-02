/** A Mermaid figure in a docs page (2026-12-02). Loaded only when a page has one, so the rest of the site never carries Mermaid.
 * Colours come from Terminal's tokens, read from the page at run time (Mermaid needs real colour values, not var(--...)). */
import { useEffect, useId, useState } from "react";

let ready: Promise<typeof import("mermaid").default> | null = null;

function load() {
  ready ??= import("mermaid").then(({ default: mermaid }) => {
    const css = getComputedStyle(document.documentElement);
    const v = (name: string) => css.getPropertyValue(name).trim();
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      theme: "base",
      fontFamily: v("--font-sans"),
      themeVariables: {
        fontFamily: v("--font-sans"),
        fontSize: "13px",
        background: v("--panel"),
        primaryColor: v("--panel-2"),
        primaryBorderColor: v("--border"),
        primaryTextColor: v("--text"),
        secondaryColor: v("--accent-soft"),
        secondaryBorderColor: v("--accent-soft-2"),
        tertiaryColor: v("--panel-3"),
        tertiaryBorderColor: v("--border"),
        lineColor: v("--muted"),
        textColor: v("--text"),
        clusterBkg: v("--panel-2"),
        clusterBorder: v("--border"),
        edgeLabelBackground: v("--panel"),
        noteBkgColor: v("--warn-soft"),
        noteBorderColor: v("--border"),
        noteTextColor: v("--text"),
        actorBkg: v("--panel-2"),
        actorBorder: v("--border"),
        actorTextColor: v("--text"),
        signalColor: v("--text-2"),
        signalTextColor: v("--text"),
        labelBoxBkgColor: v("--panel-2"),
        labelBoxBorderColor: v("--border"),
      },
      flowchart: { curve: "basis", padding: 12, htmlLabels: true },
      sequence: { mirrorActors: false },
    });
    return mermaid;
  });
  return ready;
}

export default function Mermaid({ code }: { code: string }) {
  const id = `mm${useId().replace(/[^a-zA-Z0-9]/g, "")}`;
  const [svg, setSvg] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    load()
      .then((m) => m.render(id, code))
      .then((r) => live && setSvg(r.svg))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)));
    return () => {
      live = false;
    };
  }, [code, id]);
  if (error) return <pre className="dz-fig dz-pre num">{`The figure could not be drawn: ${error}\n\n${code}`}</pre>;
  if (!svg) return <div className="dz-fig dz-fig-wait">Drawing the figure…</div>;
  // the SVG is Mermaid's output for a figure written in this repo's docs/ (securityLevel strict), not user input
  return <figure className="dz-fig dz-mermaid" dangerouslySetInnerHTML={{ __html: svg }} />;
}
