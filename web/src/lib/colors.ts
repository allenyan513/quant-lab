/** Token colours as hex for chart canvases and SVG attributes, which do not
 *  resolve CSS variables (the same exception SweetValueLab makes, web.md).
 *  Keep in step with :root in design/terminal.css. */
export const C = {
  accent: "#1f5eff",
  accentSoft: "#c7d3f5",
  text: "#101828",
  muted: "#5b6472",
  muted2: "#98a2b3",
  border: "#dde2ea",
  border2: "#eef2f8",
  up: "#0f7b4f",
  down: "#c2410c",
  warn: "#b45309",
} as const;

/** One colour per line, in order (--series-1..5): the strategy first. */
export const SERIES = ["#1f5eff", "#101828", "#0e9384", "#7a5af8", "#c11574"] as const;

export const MONO = '"JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, monospace';
