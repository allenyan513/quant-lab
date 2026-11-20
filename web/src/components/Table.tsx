/** 可以按列排序的表格。数字列右对齐、等宽字体。行太多时先显示一部分，"显示全部"再展开。 */
import { useMemo, useState, type ReactNode } from "react";

export type Col<T> = {
  key: string;
  title: ReactNode;
  num?: boolean;
  render?: (row: T) => ReactNode;
  /** 排序用的值；不给就用 row[key]。给 false 表示这一列不能排序。 */
  sort?: ((row: T) => string | number | boolean | null | undefined) | false;
  className?: string;
};

type Props<T> = {
  rows: T[];
  cols: Col<T>[];
  rowKey: (row: T, i: number) => string;
  sort?: { key: string; desc?: boolean };
  onRowClick?: (row: T) => void;
  selected?: (row: T) => boolean;
  limit?: number;
  empty?: ReactNode;
  foot?: ReactNode;
};

export function Table<T>({ rows, cols, rowKey, sort, onRowClick, selected, limit = 600, empty, foot }: Props<T>) {
  const [by, setBy] = useState(sort);
  const [all, setAll] = useState(false);
  const sorted = useMemo(() => {
    if (!by) return rows;
    const col = cols.find((c) => c.key === by.key);
    if (!col || col.sort === false) return rows;
    const val = col.sort ?? ((r: T) => (r as Record<string, unknown>)[col.key] as string | number | null);
    const out = [...rows].sort((a, b) => {
      const x = val(a);
      const y = val(b);
      if (x === y) return 0;
      if (x === null || x === undefined) return 1;           // 空值总在最后
      if (y === null || y === undefined) return -1;
      const c = x < y ? -1 : 1;
      return by.desc ? -c : c;
    });
    return out;
  }, [rows, cols, by]);

  if (!rows.length && empty) return <div className="empty">{empty}</div>;
  const shown = all ? sorted : sorted.slice(0, limit);
  const click = (key: string) => setBy((b) => (b?.key === key ? { key, desc: !b.desc } : { key, desc: false }));
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            {cols.map((c) => (
              <th
                key={c.key}
                className={`${c.num ? "num" : ""} ${c.sort === false ? "" : "sortable"}`}
                onClick={c.sort === false ? undefined : () => click(c.key)}
              >
                {c.title}
                {by?.key === c.key ? (by.desc ? " ↓" : " ↑") : ""}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {shown.map((r, i) => (
            <tr
              key={rowKey(r, i)}
              className={`${onRowClick ? "clickable" : ""} ${selected?.(r) ? "selected" : ""}`}
              onClick={onRowClick ? () => onRowClick(r) : undefined}
            >
              {cols.map((c) => (
                <td key={c.key} className={`${c.num ? "num" : ""} ${c.className ?? ""}`}>
                  {c.render ? c.render(r) : String((r as Record<string, unknown>)[c.key] ?? "—")}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      {(sorted.length > shown.length || foot) && (
        <div className="table-foot inline">
          {sorted.length > shown.length && (
            <>
              显示了 {shown.length} / {sorted.length} 行
              <button className="small" onClick={() => setAll(true)}>
                显示全部
              </button>
            </>
          )}
          {foot}
        </div>
      )}
    </div>
  );
}
