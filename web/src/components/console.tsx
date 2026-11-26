/** Console only, built on Terminal.
 *
 * Things Terminal (src/design/) lacks and the console really needs: run status and pass/fail labels, buttons, inputs, sortable tables,
 * confirm dialog, success notice after a write, the three states while fetching (loading / error / unavailable). All assembled from Terminal's atoms
 * (Panel, PanelHead, Pill, Chip, Th, Td, Loading, Empty) and tokens; styles are in ./console.css.
 * To add a new component: first check whether src/design/ has it; if not, add it here, using only Terminal's tokens and atoms.
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { ApiError } from "../api/client";
import type { Loaded } from "../api/hooks";
import { input as inputStyle } from "../design/tool-ui";
import { Chip, cx, Empty, Loading, Panel, PanelHead, Pill, Td, Th, type PillTone } from "../design/ui";
import { productState, runState } from "../lib/grades";
import "./console.css";

/* ------------------------------------------------------------------ Labels */

/** Status of a run: Terminal's Pill, color by meaning (green = good, orange-red = bad, blue = in progress, amber = expected but missing). */
export function RunStatus({ status, errorKind, published }: { status: string; errorKind?: string | null; published?: boolean }) {
  const s = runState(status, errorKind, published);
  return <Pill tone={s.tone}>{s.text}</Pill>;
}

export function ProductStatus({ state, size }: { state: string; size?: "sm" | "md" }) {
  const s = productState(state);
  return (
    <Pill tone={s.tone} size={size}>
      {s.text}
    </Pill>
  );
}

export function Pass({ ok, children }: { ok: boolean | null | undefined; children?: ReactNode }) {
  if (ok === null || ok === undefined) return <Pill>—</Pill>;
  return <Pill tone={ok ? "up" : "down"}>{children ?? (ok ? "Passed" : "Failed")}</Pill>;
}

export type { PillTone };

/* ------------------------------------------------------------------ Buttons and inputs */

export function Button({
  kind = "default",
  children,
  onClick,
  disabled,
  type = "button",
}: {
  kind?: "default" | "primary" | "danger";
  children: ReactNode;
  onClick?: () => void;
  disabled?: boolean;
  type?: "button" | "submit";
}) {
  return (
    <button type={type} className={cx("cx-btn", kind !== "default" && `cx-btn-${kind}`)} onClick={onClick} disabled={disabled}>
      {children}
    </button>
  );
}

/** Inputs and dropdowns both use the input style of tool-ui (36px high, monospace). */
export const fieldStyle: CSSProperties = { ...inputStyle, height: 32 };
export const textStyle: CSSProperties = { ...fieldStyle, fontFamily: "var(--font-sans)" };

/** Label and control on the same row (used in toolbars, A2): "Version [v5 v]". */
export function InlineField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="cx-ifield">
      <span>{label}</span>
      {children}
    </label>
  );
}

/** A toolbar: controls 32px high, on one row. */
export function Tools({ children }: { children: ReactNode }) {
  return <div className="cx-tools">{children}</div>;
}

/** Status dot: green = good, amber = expected but missing, orange-red = bad. */
export function StatusDot({ tone }: { tone: "up" | "warn" | "down" | "muted" }) {
  return <span className={cx("cx-dot", tone !== "muted" && `cx-dot-${tone}`)} aria-hidden />;
}

/** Distribution of the five grades: one horizontal stacked bar, colors are Terminal's .grade-S ... .grade-D. */
export function GradeDist({ counts }: { counts: Record<string, number> }) {
  const total = GRADE_LETTERS.reduce((s, g) => s + (counts[g] ?? 0), 0);
  return (
    <div className="cx-dist" role="img" aria-label={GRADE_LETTERS.map((g) => `${g} ${counts[g] ?? 0}`).join(", ")}>
      {GRADE_LETTERS.map((g) =>
        counts[g] ? <span key={g} className={`grade-${g}`} style={{ flexGrow: counts[g] }} title={`${g}: ${counts[g]} (${total ? Math.round((100 * counts[g]) / total) : 0}%)`} /> : null,
      )}
    </div>
  );
}
const GRADE_LETTERS = ["S", "A", "B", "C", "D"];

/* ------------------------------------------------------------------ Three states */

export function ErrorBox({ error, retry }: { error: ApiError | Error; retry?: () => void }) {
  const unavailable = "unavailable" in error && error.unavailable;
  return (
    <Panel>
      <div className="cx-inline" role="alert">
        <Pill tone={unavailable ? "warn" : "down"}>{unavailable ? "Unavailable" : "Error"}</Pill>
        <span className={unavailable ? "c-text2" : "c-down"}>{error.message}</span>
        <span className="cx-grow" />
        {retry && !unavailable && <Chip onClick={retry}>Retry</Chip>}
      </div>
    </Panel>
  );
}

/** Render children(data) when there is data; Terminal's Loading while still fetching; ErrorBox on error. */
export function Load<T>({ q, what, children }: { q: Loaded<T>; what?: string; children: (data: T) => ReactNode }) {
  if (q.data !== undefined) return <>{children(q.data)}</>;
  if (q.error) return <ErrorBox error={q.error} retry={q.reload} />;
  return <Loading what={what} />;
}

export { Empty };

/* ------------------------------------------------------------------ Table */

export type Col<T> = {
  key: string;
  title: ReactNode;
  num?: boolean;
  render?: (row: T) => ReactNode;
  /** Value used for sorting; row[key] if not given. false: this column cannot be sorted. */
  sort?: ((row: T) => string | number | boolean | null | undefined) | false;
  /** Long-text column: wraps. */
  wrap?: boolean;
  color?: string;
  /** Fixed width (px): number columns 80-120, with their label column right next to them. */
  width?: number;
};

/** A table sortable by column: Terminal's Th / Td, wrapped in a flush Panel with x-scroll. With too many rows only part is shown first. */
export function DataTable<T>({
  rows,
  cols,
  rowKey,
  sort,
  onRowClick,
  selected,
  limit = 600,
  empty,
  foot,
  head,
  fit,
  scroll,
}: {
  rows: T[];
  cols: Col<T>[];
  rowKey: (row: T, i: number) => string;
  sort?: { key: string; desc?: boolean };
  onRowClick?: (row: T) => void;
  selected?: (row: T) => boolean;
  limit?: number;
  empty?: ReactNode;
  foot?: ReactNode;
  head?: ReactNode;
  /** All columns have fixed width: number columns sit next to the label column, and a final empty column absorbs the extra width (the table is as wide as the panel). */
  fit?: boolean;
  /** The table scrolls by itself (max 70vh) with a sticky header. For tables with many rows. */
  scroll?: boolean;
}) {
  const [by, setBy] = useState(sort);
  const [all, setAll] = useState(false);
  const sorted = useMemo(() => {
    const col = by && cols.find((c) => c.key === by.key);
    if (!by || !col || col.sort === false) return rows;
    const val = col.sort ?? ((r: T) => (r as Record<string, unknown>)[col.key] as string | number | null);
    return [...rows].sort((a, b) => {
      const x = val(a);
      const y = val(b);
      if (x === y) return 0;
      if (x === null || x === undefined) return 1; // empty values always go last
      if (y === null || y === undefined) return -1;
      const c = x < y ? -1 : 1;
      return by.desc ? -c : c;
    });
  }, [rows, cols, by]);
  const shown = all ? sorted : sorted.slice(0, limit);
  const click = (key: string) => setBy((b) => (b?.key === key ? { key, desc: !b.desc } : { key, desc: false }));
  return (
    <Panel flush>
      {head}
      {!rows.length && empty ? (
        <Empty>{empty}</Empty>
      ) : (
        <div className={scroll ? "cx-scroll" : "x-scroll"}>
          <table>
            <thead>
              <tr>
                {cols.map((c) => (
                  <Th key={c.key} align={c.num ? "right" : "left"} width={c.width}>
                    {c.sort === false ? (
                      c.title
                    ) : (
                      <button type="button" className="cx-sort" onClick={() => click(c.key)}>
                        {c.title}
                        {by?.key === c.key ? (by.desc ? " ↓" : " ↑") : ""}
                      </button>
                    )}
                  </Th>
                ))}
                {fit && <Th className="cx-fill" />}
              </tr>
            </thead>
            <tbody>
              {shown.map((r, i) => (
                <tr key={rowKey(r, i)} className={cx(onRowClick && "cx-click", selected?.(r) && "cx-sel")} onClick={onRowClick ? () => onRowClick(r) : undefined}>
                  {cols.map((c) => (
                    <Td key={c.key} num={c.num} color={c.color} className={c.wrap ? "cx-wrap" : "ui-nw"}>
                      {c.render ? c.render(r) : String((r as Record<string, unknown>)[c.key] ?? "—")}
                    </Td>
                  ))}
                  {fit && <Td className="cx-fill" />}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {(sorted.length > shown.length || foot) && (
        <div className="cx-foot">
          {sorted.length > shown.length && (
            <>
              <span>
                Showing {shown.length} / {sorted.length} rows
              </span>
              <Chip onClick={() => setAll(true)}>Show all</Chip>
            </>
          )}
          {foot}
        </div>
      )}
    </Panel>
  );
}

/* ------------------------------------------------------------------ Dialogs and notices */

/** Confirm dialog: every write goes through it. No request is sent before confirming; on failure the dialog stays open and shows the error inside. */
export function ConfirmDialog({
  title,
  children,
  confirm = "Confirm",
  danger,
  ready = true,
  onConfirm,
  onClose,
}: {
  title: string;
  children: ReactNode;
  confirm?: string;
  danger?: boolean;
  ready?: boolean;
  onConfirm: () => Promise<unknown>;
  onClose: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string>();
  useEffect(() => {
    const esc = (e: KeyboardEvent) => e.key === "Escape" && !busy && onClose();
    window.addEventListener("keydown", esc);
    return () => window.removeEventListener("keydown", esc);
  }, [busy, onClose]);
  const go = async () => {
    setBusy(true);
    setError(undefined);
    try {
      await onConfirm();
      onClose();
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  };
  return (
    <div className="cx-backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="cx-dialog" role="dialog" aria-modal="true" aria-label={title}>
        <Panel flush>
          <PanelHead title={title} />
          <div className="cx-dialog-body">
            {children}
            {error && (
              <div className="cx-inline">
                <Pill tone="down">Failed</Pill>
                <span className="c-down">{error}</span>
              </div>
            )}
            <div className="cx-actions">
              <Button onClick={onClose} disabled={busy}>
                Cancel
              </Button>
              <Button kind={danger ? "danger" : "primary"} onClick={go} disabled={busy || !ready}>
                {busy ? "Submitting…" : confirm}
              </Button>
            </div>
          </div>
        </Panel>
      </div>
    </div>
  );
}

const ToastCtx = createContext<(text: string) => void>(() => {});

export function ToastProvider({ children }: { children: ReactNode }) {
  const [text, setText] = useState<string>();
  const timer = useRef<number>(undefined);
  const show = useCallback((t: string) => {
    setText(t);
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => setText(undefined), 3000);
  }, []);
  return (
    <ToastCtx.Provider value={show}>
      {children}
      {text && (
        <div className="cx-toast" role="status">
          {text}
        </div>
      )}
    </ToastCtx.Provider>
  );
}

export const useToast = () => useContext(ToastCtx);

/* ------------------------------------------------------------------ Read-only code and logs */

export function CodeLines({ lines, first = 1, error }: { lines: string[]; first?: number; error?: (line: string) => boolean }) {
  return (
    <div className="cx-code">
      <table>
        <tbody>
          {lines.map((l, i) => (
            <tr key={i}>
              <td className="cx-ln">{first + i}</td>
              <td className={error?.(l) ? "cx-err" : undefined}>{l}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
