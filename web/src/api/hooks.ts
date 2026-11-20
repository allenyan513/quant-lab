import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, get, getText } from "./client";

export type Loaded<T> = { data?: T; error?: ApiError; loading: boolean; reload: () => void };

/** 看过的页面的数据，按请求路径存最近的 CACHE_SIZE 个。切回一个看过的页面时先显示上次的数据，同时在后台重新取，
 * 取回来再换上（loading 在这期间是 true）。数据只在这个浏览器标签页的内存里，刷新页面就没了。 */
const CACHE_SIZE = 40;
const cache = new Map<string, unknown>();

function remember(path: string, data: unknown) {
  cache.delete(path);
  cache.set(path, data);
  while (cache.size > CACHE_SIZE) cache.delete(cache.keys().next().value as string);
}

/** 测试用：清掉缓存。 */
export function clearApiCache() {
  cache.clear();
}

/** 取数、加载中、出错、定时刷新。path 为 null 时不取。刷新时保留已经显示的数据（不闪）。
 * 看过的路径先用缓存里的数据顶上，再在后台刷新（见上面的 cache）。 */
export function useApi<T>(path: string | null, opts: { refresh?: number; text?: boolean } = {}): Loaded<T> {
  const [state, setState] = useState<{ data?: T; error?: ApiError; loading: boolean; path?: string | null }>(() => ({
    loading: path !== null,
    path,
    data: path === null ? undefined : (cache.get(path) as T | undefined),
  }));
  const [n, setN] = useState(0);
  const live = useRef(0);
  const reload = useCallback(() => setN((x) => x + 1), []);

  useEffect(() => {
    if (path === null) {
      setState({ loading: false });
      return;
    }
    const id = ++live.current;
    setState((s) => (s.path === path ? { ...s, loading: true } : { loading: true, path, data: cache.get(path) as T | undefined }));
    const call = opts.text ? (getText(path) as Promise<unknown> as Promise<T>) : get<T>(path);
    call.then(
      (data) => {
        remember(path, data);
        if (id === live.current) setState({ data, loading: false, path });
      },
      (e: ApiError) => id === live.current && setState((s) => ({ ...s, error: e, loading: false, path })),
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, n]);

  useEffect(() => {
    if (!opts.refresh || path === null) return;
    const t = setInterval(reload, opts.refresh * 1000);
    return () => clearInterval(t);
  }, [opts.refresh, path, reload]);

  // path 刚变、effect 还没跑的那一次渲染：直接用缓存里的（没有就是 undefined），不显示上一个路径的数据
  const data = state.path === path ? state.data : path === null ? undefined : (cache.get(path) as T | undefined);
  return { data, error: state.path === path ? state.error : undefined, loading: state.path === path ? state.loading : path !== null, reload };
}
