/** 后台专用、基于 Terminal。
 *
 * Terminal（src/design/）没有、后台又确实需要的几样东西：运行状态和过线与否的标签、按钮、输入框、可以排序的表格、
 * 确认对话框、写操作成功的提示、取数时的三种状态（取数中 / 出错 / 暂不可用）。全部用 Terminal 的原子
 * （Panel、PanelHead、Pill、Chip、Th、Td、Loading、Empty）和 token 拼出来，样式在 ./console.css。
 * 要加新组件：先看 src/design/ 有没有；没有再加在这里，只用 Terminal 的 token 和原子。
 */
import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import type { ApiError } from "../api/client";
import type { Loaded } from "../api/hooks";
import { input as inputStyle } from "../design/tool-ui";
import { Chip, cx, Empty, Loading, Panel, PanelHead, Pill, Td, Th, type PillTone } from "../design/ui";
import { productState, runState } from "../lib/grades";
import "./console.css";

/* ------------------------------------------------------------------ 标签 */

/** 一次运行的状态：Terminal 的 Pill，颜色按含义（绿 = 好、橙红 = 坏、蓝 = 进行中、琥珀 = 该有还没有）。 */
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

/* ------------------------------------------------------------------ 按钮和输入 */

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

/** 输入框和下拉框都用 tool-ui 的 input 样式（36px 高、等宽字体）。 */
export const fieldStyle: CSSProperties = { ...inputStyle, height: 32 };
export const textStyle: CSSProperties = { ...fieldStyle, fontFamily: "var(--font-sans)" };

/** 标签和控件在同一行（工具栏里用，A2）："版本 [v5 ▾]"。 */
export function InlineField({ label, children }: { label: string; children: ReactNode }) {
  return (
    <label className="cx-ifield">
      <span>{label}</span>
      {children}
    </label>
  );
}

/** 一条工具栏：控件 32px 高、同一行。 */
export function Tools({ children }: { children: ReactNode }) {
  return <div className="cx-tools">{children}</div>;
}

/** 状态点：绿 = 好，琥珀 = 该有还没有，橙红 = 坏。 */
export function StatusDot({ tone }: { tone: "up" | "warn" | "down" | "muted" }) {
  return <span className={cx("cx-dot", tone !== "muted" && `cx-dot-${tone}`)} aria-hidden />;
}

/** 五档的分布：一条横向堆叠的条，颜色是 Terminal 的 .grade-S … .grade-D。 */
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

/* ------------------------------------------------------------------ 三种状态 */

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

/** 有数据就渲染 children(data)；还在取就是 Terminal 的 Loading；出错就 ErrorBox。 */
export function Load<T>({ q, what, children }: { q: Loaded<T>; what?: string; children: (data: T) => ReactNode }) {
  if (q.data !== undefined) return <>{children(q.data)}</>;
  if (q.error) return <ErrorBox error={q.error} retry={q.reload} />;
  return <Loading what={what} />;
}

export { Empty };

/* ------------------------------------------------------------------ 表格 */

export type Col<T> = {
  key: string;
  title: ReactNode;
  num?: boolean;
  render?: (row: T) => ReactNode;
  /** 排序用的值；不给就用 row[key]。false：这一列不能排序。 */
  sort?: ((row: T) => string | number | boolean | null | undefined) | false;
  /** 长文字的列：换行。 */
  wrap?: boolean;
  color?: string;
  /** 固定宽（px）：数字列 80–120，紧挨着它的标签列。 */
  width?: number;
};

/** 可以按列排序的表格：Terminal 的 Th / Td，外面是 flush 的 Panel 和 x-scroll。行太多先显示一部分。 */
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
  /** 列都是固定宽：数字列紧挨着标签列，最后加一个空列吃掉多出来的宽度（表格和面板一样宽）。 */
  fit?: boolean;
  /** 表格自己滚动（最高 70vh），表头 sticky。行多的表用。 */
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
      if (x === null || x === undefined) return 1; // 空值总在最后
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

/* ------------------------------------------------------------------ 对话框和提示 */

/** 确认对话框：写操作都走它。确认之前不发请求；失败时对话框不关，错误显示在里面。 */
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

/* ------------------------------------------------------------------ 只读的代码和日志 */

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
