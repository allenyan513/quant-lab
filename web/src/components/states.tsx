/** 统一的状态表示（M6 文档 4.4 节）：加载中是骨架占位，出错是一句中文加"重试"，503 显示提供者给的说明，
 *  没有数据是一句为什么和下一步。 */
import type { ReactNode } from "react";
import type { ApiError } from "../api/client";
import type { Loaded } from "../api/hooks";

export function Skeleton({ rows = 4 }: { rows?: number }) {
  return (
    <div className="skeleton" aria-label="加载中">
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} style={{ width: `${90 - ((i * 17) % 40)}%` }} />
      ))}
    </div>
  );
}

export function ErrorBox({ error, retry }: { error: ApiError | Error; retry?: () => void }) {
  const unavailable = "unavailable" in error && error.unavailable;
  return (
    <div className={`error-box ${unavailable ? "unavailable" : ""}`} role="alert">
      <span>
        {unavailable ? "暂不可用：" : ""}
        {error.message}
      </span>
      {retry && !unavailable && (
        <button className="small" onClick={retry}>
          重试
        </button>
      )}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="empty">{children}</div>;
}

/** 有数据就渲染 children(data)；还在取就骨架；出错就 ErrorBox。 */
export function Load<T>({ q, rows, children }: { q: Loaded<T>; rows?: number; children: (data: T) => ReactNode }) {
  if (q.data !== undefined) return <>{children(q.data)}</>;
  if (q.error) return <ErrorBox error={q.error} retry={q.reload} />;
  return <Skeleton rows={rows} />;
}
