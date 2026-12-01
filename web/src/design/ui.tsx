/* Atoms of sweetvaluelab's "Terminal" design system.
 * Source: services/web/components/ui.tsx at quant-trading commit c1f7bab4. Do not edit here: change it in quant-trading, then copy it over.
 * Differences from the original (only these):
 *   1. Site click tracking removed: PanelLink and Row no longer take TrackAttrs (@/lib/track-delegate is not copied).
 *   2. The <a href> of PanelLink and Row is replaced with react-router's <Link to> (the dashboard is a single-page app; the router's basename adds /dashboard).
 *   3. Loading's text is "Loading <what>..." in English (all UI text in the repo is English).
 */
/**
 * The atoms of the "Terminal" design system (design canvas: SweetValueLab
 * Redesign, option B). Every panel, KPI tile, chip, pill and table cell on the
 * public surface is one of these — pages compose them and never re-invent a
 * bordered box. Colour comes only from the tokens in `src/globals.css`.
 *
 * STYLED BY CLASS, NOT BY `style` (the `.ui-*` block at the end of globals.css).
 * These atoms are in every one of ~4,500 prerendered pages, a stock tab carries
 * a thousand table cells, and a cell's inline style was ~110 bytes — before this
 * change 61% of the prerendered HTML was `style="…"` attributes repeating the
 * same few dozen declarations. Only what varies per instance (a width, a tone
 * that is not a token, a caller's `style`) is still written inline.
 */
import type { CSSProperties, ReactNode } from "react";
import { Link } from "react-router-dom";

/** Join class names, dropping the empty ones. */
export function cx(...names: (string | false | null | undefined)[]): string | undefined {
  return names.filter(Boolean).join(" ") || undefined;
}

type Tone = "up" | "down" | "muted" | "accent";
/** The tone → colour classes shared by the atoms (`.c-up` …). */
const toneClass = (tone: Tone | undefined) => (tone ? `c-${tone}` : undefined);

/* ---------------------------------------------------------------- panels */

/** A white bordered surface. `flush` when the children are a table or a list
 *  that draws its own edges; otherwise 16px of padding. */
export function Panel({ children, flush, style, className }: { children: ReactNode; flush?: boolean; style?: CSSProperties; className?: string }) {
  return (
    <div className={cx("ui-panel", flush && "ui-flush", className)} style={style}>
      {children}
    </div>
  );
}

/** A panel's title bar: heading left, a note or controls right. */
export function PanelHead({ title, note, children, as: Tag = "h2" }: { title: ReactNode; note?: ReactNode; children?: ReactNode; as?: "h2" | "h3" | "div" }) {
  return (
    <div className="ui-ph">
      <Tag className="ui-ph-t">{title}</Tag>
      {note && <span className="ui-meta">{note}</span>}
      {children && <div className="ui-ph-x">{children}</div>}
    </div>
  );
}

/** A panel's bottom row: a note left, an action or link right. */
export function PanelFoot({ children, style }: { children: ReactNode; style?: CSSProperties }) {
  return (
    <div className="ui-pf" style={style}>
      {children}
    </div>
  );
}

/** The "All N →" link that closes a panel. */
export function PanelLink({ href, children, onClick }: { href: string; children: ReactNode; onClick?: () => void }) {
  return (
    <Link to={href} onClick={onClick} className="ui-pl">
      <span>{children}</span>
      <span aria-hidden>→</span>
    </Link>
  );
}

/* ------------------------------------------------------------------- KPIs */

/** One number with a label. Sits inside a `KpiStrip` or on its own in a Panel. */
export function Kpi({ label, value, sub, tone, size = "md" }: { label: ReactNode; value: ReactNode; sub?: ReactNode; tone?: Tone; size?: "sm" | "md" | "lg" }) {
  return (
    <div className="ui-kpi">
      <span className="ui-meta ui-ell">{label}</span>
      <span className={cx("num ui-kpi-v", size !== "md" && `ui-kpi-${size}`, toneClass(tone))}>{value}</span>
      {sub && <span className="ui-meta">{sub}</span>}
    </div>
  );
}

/** A row of KPI cells with hairline dividers — one panel, N columns. */
export function KpiStrip({ children, columns }: { children: ReactNode; columns: number }) {
  return (
    <div
      className={cx("ui-kstrip", columns <= 4 ? "kpi-strip-4" : "kpi-strip")}
      style={{ gridTemplateColumns: `repeat(${columns}, minmax(0, 1fr))` }}
    >
      {children}
    </div>
  );
}

/** A cell inside `KpiStrip`. */
export function KpiCell(props: Parameters<typeof Kpi>[0]) {
  return (
    <div className="ui-kcell">
      <Kpi {...props} />
    </div>
  );
}

/** A standalone number tile (four of these under a hero). */
export function StatTile({ label, value, tone }: { label: ReactNode; value: ReactNode; tone?: "up" | "down" | "muted" }) {
  return (
    <Panel className="ui-tile">
      <Kpi label={label} value={value} tone={tone} size="lg" />
    </Panel>
  );
}

/* ------------------------------------------------------------ chips, pills */

/** A filter chip. Pressed = solid ink. Real `<button>` so it is keyboard-reachable. */
export function Chip({ children, pressed, onClick, style, title }: { children: ReactNode; pressed?: boolean; onClick?: () => void; style?: CSSProperties; title?: string }) {
  return (
    <button
      type="button"
      aria-pressed={pressed}
      onClick={onClick}
      title={title}
      className="chip"
      style={style}
    >
      {children}
    </button>
  );
}

/** A small segmented control: [A | B | C]. */
export function Segmented<T extends string>({ options, value, onChange, mono }: { options: readonly { key: T; label: ReactNode }[]; value: T; onChange: (v: T) => void; mono?: boolean }) {
  return (
    <div className="ui-seg">
      {options.map((o) => {
        const on = o.key === value;
        return (
          <button
            key={o.key}
            type="button"
            aria-pressed={on}
            onClick={() => onChange(o.key)}
            className={mono ? "num" : undefined}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

export type PillTone = "up" | "down" | "accent" | "muted" | "warn";

/** A tinted label: "69% discount", "reduced −6%", "a quarter behind". */
export function Pill({ children, tone = "muted", mono, size = "sm" }: { children: ReactNode; tone?: PillTone; mono?: boolean; size?: "sm" | "md" }) {
  return <span className={cx("ui-pill", `ui-pill-${tone}`, size === "md" && "ui-pill-md", mono && "num")}>{children}</span>;
}

/* -------------------------------------------------------------------- bars */

/** A horizontal proportion bar, 0..1 of the track. */
export function Bar({ value, tone = "accent", width = 140, height = 6 }: { value: number; tone?: "accent" | "up" | "down" | "muted"; width?: number | string; height?: number }) {
  const pct = Math.max(0, Math.min(1, value)) * 100;
  // The default 140 × 6 track is the class; any other size is written inline.
  const size = width === 140 && height === 6 ? undefined : { width, height, borderRadius: height / 2 };
  return (
    <span className="ui-bar" style={size} aria-hidden>
      <span className={`ui-bar-${tone}`} style={{ width: `${+pct.toFixed(2)}%` }} />
    </span>
  );
}

/** A diverging bar: zero in the middle, negative grows left, positive right. */
export function GapBar({ value, max = 100, width = 120, height = 6 }: { value: number | null | undefined; max?: number; width?: number; height?: number }) {
  if (value == null || !Number.isFinite(value)) return <span style={{ display: "inline-block", width, height }} aria-hidden />;
  const clamped = Math.max(-max, Math.min(max, value));
  const half = width / 2;
  const len = Math.max(2, (Math.abs(clamped) / max) * half);
  const neutral = Math.abs(value) < 0.5;
  const fill = neutral ? "var(--muted-2)" : value > 0 ? "var(--up)" : "var(--down)";
  return (
    <span style={{ position: "relative", display: "inline-block", width, height, background: "var(--panel-3)", borderRadius: height / 2, verticalAlign: "middle", flexShrink: 0 }} aria-hidden>
      <span style={{ position: "absolute", top: 0, left: value >= 0 ? half : half - len, width: len, height, background: fill, borderRadius: height / 2 }} />
    </span>
  );
}

/* ------------------------------------------------------------------ tables */

export type Align = "left" | "right" | "center";

/** Header cell: mono caps, muted, on the panel-2 tint. */
export function Th({ children, align = "left", width, style, className }: { children?: ReactNode; align?: Align; width?: number | string; style?: CSSProperties; className?: string }) {
  return (
    <th scope="col" className={cx("num ui-th", alignClass(align), className)} style={width === undefined ? style : { width, ...style }}>
      {children}
    </th>
  );
}

/** A cell's `color` is nearly always a token; those are a class each (`color:var(--muted)`
 *  alone was 139,000 attributes across the prerendered pages). Anything else stays inline. */
const TOKEN_COLOR: Record<string, string> = {
  "var(--text)": "c-text",
  "var(--text-2)": "c-text2",
  "var(--muted)": "c-muted",
  "var(--muted-2)": "c-muted2",
  "var(--up)": "c-up",
  "var(--down)": "c-down",
  "var(--accent)": "c-accent",
  "var(--accent-ink)": "c-accent-ink",
};

/** Left is every cell's default; the other two are a class each. */
const alignClass = (align: Align) => (align === "left" ? undefined : `ta-${align}`);

/** Body cell. `num` for figures (mono, tabular, right by default). */
export function Td({ children, align, num, color, style, colSpan, className }: { children?: ReactNode; align?: Align; num?: boolean; color?: string; style?: CSSProperties; colSpan?: number; className?: string }) {
  return (
    <td
      className={cx(num ? "num ui-tdn" : "ui-td", align && align !== (num ? "right" : "left") && `ta-${align}`, color && TOKEN_COLOR[color], className)}
      colSpan={colSpan}
      style={color === undefined || TOKEN_COLOR[color] ? style : { color, ...style }}
    >
      {children}
    </td>
  );
}

/** Row header cell for statement-style tables (label in the first column). */
export function TdLabel({ children, indent, bold }: { children: ReactNode; indent?: boolean; bold?: boolean }) {
  return (
    <th scope="row" className={cx("ui-tdl", indent && "ui-tdl-in", bold && "ui-tdl-b")}>
      {children}
    </th>
  );
}

/* ------------------------------------------------------------------- lists */

/** A tappable list row (48–60px). Used where a table would be too wide on a phone. */
export function Row({ href, children, height = 48, onClick }: { href?: string; children: ReactNode; height?: number; onClick?: () => void }) {
  const style = height === 48 ? undefined : { height };
  if (href)
    return (
      <Link to={href} onClick={onClick} className="ui-row row-link" style={style}>
        {children}
      </Link>
    );
  return (
    <div className="ui-row" style={style}>
      {children}
    </div>
  );
}

/** Two stacked lines inside a Row: primary + secondary. */
export function Stack({ primary, secondary, align = "left", grow }: { primary: ReactNode; secondary?: ReactNode; align?: "left" | "right"; grow?: boolean }) {
  return (
    <span className={cx("ui-stack", grow && "ui-grow", align === "right" && "ui-stack-r")}>
      <span className="ui-stack-1 ui-ell">{primary}</span>
      {secondary && <span className="ui-stack-2 ui-ell">{secondary}</span>}
    </span>
  );
}

/* --------------------------------------------------------------- misc text */

export function Muted({ children, size = 13, style }: { children: ReactNode; size?: number; style?: CSSProperties }) {
  return (
    <p className="ui-muted" style={size === 13 ? style : { fontSize: size, ...style }}>
      {children}
    </p>
  );
}

/** `data-loading` marks a view still waiting for its data: the prerender lists a
 *  page rendered WITH the night's data whose HTML still carries it, and the
 *  release gate fails on that list (release #978 shipped such a home page). */
export function Loading({ what = "data" }: { what?: string }) {
  return (
    <p role="status" className="ui-empty" data-loading="">
      Loading {what}…
    </p>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <p className="ui-empty ta-center">{children}</p>;
}

export function Grid({ children, min = 180 }: { children: ReactNode; min?: number }) {
  return <div style={{ display: "grid", gridTemplateColumns: `repeat(auto-fill, minmax(${min}px, 1fr))`, gap: 12 }}>{children}</div>;
}

/** `dl` of label/value pairs, one per line, hairline between. */
export function Facts({ rows }: { rows: { label: ReactNode; value: ReactNode; num?: boolean }[] }) {
  return (
    <dl className="ui-facts">
      {rows.map((r, i) => (
        <div key={i} className="ui-contents">
          <dt>{r.label}</dt>
          <dd className={r.num === false ? undefined : "num"}>{r.value}</dd>
        </div>
      ))}
    </dl>
  );
}
