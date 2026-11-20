/** 确认对话框。写操作都走它：确认之前不发请求；失败时对话框不关，错误显示在里面。 */
import { useEffect, useState, type ReactNode } from "react";

type Props = {
  title: string;
  children: ReactNode;
  confirm?: string;
  danger?: boolean;
  /** false 时确认按钮灰掉（比如没手打版本号）。 */
  ready?: boolean;
  onConfirm: () => Promise<unknown>;
  onClose: () => void;
};

export function ConfirmDialog({ title, children, confirm = "确认", danger, ready = true, onConfirm, onClose }: Props) {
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
    <div className="backdrop" onMouseDown={(e) => e.target === e.currentTarget && !busy && onClose()}>
      <div className="dialog" role="dialog" aria-modal="true" aria-label={title}>
        <h2>{title}</h2>
        {children}
        {error && <div className="error">{error}</div>}
        <div className="actions">
          <button onClick={onClose} disabled={busy}>
            取消
          </button>
          <button className={danger ? "danger" : "primary"} onClick={go} disabled={busy || !ready}>
            {busy ? "提交中…" : confirm}
          </button>
        </div>
      </div>
    </div>
  );
}
