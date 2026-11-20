import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, get, getText } from "./client";

export type Loaded<T> = { data?: T; error?: ApiError; loading: boolean; reload: () => void };

/** 取数、加载中、出错、定时刷新。path 为 null 时不取。刷新时保留已经显示的数据（不闪）。 */
export function useApi<T>(path: string | null, opts: { refresh?: number; text?: boolean } = {}): Loaded<T> {
  const [state, setState] = useState<{ data?: T; error?: ApiError; loading: boolean; path?: string | null }>({ loading: path !== null });
  const [n, setN] = useState(0);
  const live = useRef(0);
  const reload = useCallback(() => setN((x) => x + 1), []);

  useEffect(() => {
    if (path === null) {
      setState({ loading: false });
      return;
    }
    const id = ++live.current;
    setState((s) => (s.path === path ? { ...s, loading: true } : { loading: true, path }));
    const call = opts.text ? (getText(path) as Promise<unknown> as Promise<T>) : get<T>(path);
    call.then(
      (data) => id === live.current && setState({ data, loading: false, path }),
      (e: ApiError) => id === live.current && setState((s) => ({ ...s, error: e, loading: false, path })),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, n]);

  useEffect(() => {
    if (!opts.refresh || path === null) return;
    const t = setInterval(reload, opts.refresh * 1000);
    return () => clearInterval(t);
  }, [opts.refresh, path, reload]);

  return { data: state.path === path ? state.data : undefined, error: state.path === path ? state.error : undefined, loading: state.loading, reload };
}
