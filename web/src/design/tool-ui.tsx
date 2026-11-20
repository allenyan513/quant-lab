/* sweetvaluelab 的 "Terminal" 设计系统里工具页用的原子（样式对象的写法：输入框、按钮、表格、FAQ）。
 * 来源：quant-trading 提交 c1f7bab4 的 services/web/components/tool-ui.tsx。不要在这里改：在 quant-trading 改，再搬过来。
 * 和原文的差别：FaqEntry 的类型原来从 @/lib/seo 导入，这里就地定义成 [问题, 回答]；ui 的导入路径改成相对路径。
 */
/**
 * Presentation atoms shared by the public `/tools/*` pages: the results panel,
 * form controls, the KPI, the table cells and the FAQ list. Same design system
 * as `components/ui.tsx` (this file keeps the style-object API the tool pages
 * were written against); nothing here knows what a backtest is.
 */
import type { CSSProperties, ReactNode } from "react";
import { Kpi as KpiAtom, cx } from "./ui";

/** 网站里是 @/lib/seo 的类型：[问题, 回答]。 */
type FaqEntry = readonly [string, string];

export const panel: CSSProperties = {
  border: "1px solid var(--border)",
  background: "var(--panel)",
  borderRadius: "var(--radius)",
  padding: 16,
  marginBottom: 16,
};

export const input: CSSProperties = {
  height: 36,
  padding: "0 10px",
  borderRadius: "var(--radius-sm)",
  border: "1px solid var(--border)",
  background: "var(--panel)",
  color: "var(--text)",
  fontSize: 13,
  fontFamily: "var(--font-mono)",
  fontVariantNumeric: "tabular-nums",
};

export const chip: CSSProperties = {
  height: 28,
  padding: "0 10px",
  borderRadius: 999,
  border: "1px solid var(--border)",
  background: "var(--panel)",
  color: "var(--text-2)",
  fontSize: 12,
  fontWeight: 500,
  cursor: "pointer",
};

export const primary: CSSProperties = {
  height: 44,
  padding: "0 20px",
  borderRadius: "var(--radius-sm)",
  border: "none",
  background: "var(--accent)",
  color: "#ffffff",
  fontSize: 14,
  fontWeight: 600,
  cursor: "pointer",
};

export const table: CSSProperties = { width: "100%", borderCollapse: "collapse", fontSize: 13, minWidth: 420 };
/** Section heading inside a results panel. */
export const h2Style: CSSProperties = { fontFamily: "var(--font-display)", fontSize: "var(--fs-h3)", fontWeight: 700, margin: "0 0 4px", letterSpacing: -0.2 };
export const subStyle: CSSProperties = { fontSize: 12.5, color: "var(--muted)", margin: "0 0 12px" };

export function Field({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="tu-field">
      {label}
      {children}
    </label>
  );
}

export function Kpi({ label, value, sub, tone }: { label: string; value: string; sub?: string; tone?: "up" | "down" }) {
  return <KpiAtom label={label} value={value} sub={sub} tone={tone} />;
}

export function Th({ children, align = "left", className }: { children: ReactNode; align?: "left" | "right"; className?: string }) {
  return (
    <th scope="col" className={cx("num ui-th tu-th", align === "right" && "ta-right", className)}>
      {children}
    </th>
  );
}

export function Td({ children, align = "left", color }: { children: ReactNode; align?: "left" | "right"; color?: string }) {
  return (
    <td className={cx("tu-td", align === "right" && "num ta-right")} style={color === undefined ? undefined : { color }}>
      {children}
    </td>
  );
}

export function Note({ title, children }: { title: string; children: ReactNode }) {
  return (
    <div>
      <h3 className="tu-note-t">{title}</h3>
      <p className="tu-note">{children}</p>
    </div>
  );
}

/**
 * FAQ rendered FROM the same array that becomes FAQPage JSON-LD. Google requires
 * the answer to be visible on the page — so it is a real `<details>` that opens
 * (the text is in the DOM either way), one array feeding both outputs.
 */
export function FaqList({ items, open }: { items: readonly FaqEntry[]; open?: boolean }) {
  return (
    <div className="tu-faq">
      {items.map(([q, a]) => (
        <details key={q} open={open}>
          <summary>{q}</summary>
          <p>{a}</p>
        </details>
      ))}
    </div>
  );
}
