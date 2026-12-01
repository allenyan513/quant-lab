import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, get, getText } from "./client";

export type Loaded<T> = { data?: T; error?: ApiError; loading: boolean; reload: () => void };

/** Data of pages already seen, keeping the latest CACHE_SIZE by request path. When switching back to a page seen before, show the last data first and refetch in the background,
 * then swap in the result (loading is true meanwhile). The data lives only in this browser tab's memory and is gone on refresh. */
const CACHE_SIZE = 40;
const cache = new Map<string, unknown>();

function remember(path: string, data: unknown) {
  cache.delete(path);
  cache.set(path, data);
  while (cache.size > CACHE_SIZE) cache.delete(cache.keys().next().value as string);
}

/** Requests on their way, by path: two components asking for the same path at the same time (the top bar and the Overview both read
 * /overview, the left nav and a page /team/strategies) share one request instead of sending two (2026-12-01). */
const inflight = new Map<string, Promise<unknown>>();

export function shared<T>(key: string, start: () => Promise<T>): Promise<T> {
  const got = inflight.get(key);
  if (got) return got as Promise<T>;
  const p = start().finally(() => inflight.delete(key));
  inflight.set(key, p);
  return p;
}

/** For tests: clear the cache. */
export function clearApiCache() {
  cache.clear();
  inflight.clear();
}

type Visibility = Pick<Document, "hidden" | "addEventListener" | "removeEventListener">;

/** Call tick every `seconds`, but only while the tab is visible: a hidden tab (another tab in front, window minimized) sends no requests,
 * so a forgotten dashboard tab does not keep the Cloud Run service busy all day. Coming back, tick once right away if a full interval has
 * passed since the last tick (the data may be stale), then resume. Returns the function that stops it. */
export function poll(seconds: number, tick: () => void, doc: Visibility = document): () => void {
  const ms = seconds * 1000;
  let timer: ReturnType<typeof setInterval> | undefined;
  let last = Date.now();
  const run = () => {
    last = Date.now();
    tick();
  };
  const start = () => {
    if (timer === undefined) timer = setInterval(run, ms);
  };
  const stop = () => {
    if (timer !== undefined) clearInterval(timer);
    timer = undefined;
  };
  const onChange = () => {
    if (doc.hidden) return stop();
    if (Date.now() - last >= ms) run();
    start();
  };
  if (!doc.hidden) start();
  doc.addEventListener("visibilitychange", onChange);
  return () => {
    stop();
    doc.removeEventListener("visibilitychange", onChange);
  };
}

/** Fetch data, loading state, errors, periodic refresh (only while the tab is visible, see poll). Nothing is fetched when path is null. A refresh keeps the data already shown (no flicker).
 * Paths seen before first use the cached data and then refresh in the background (see cache above). */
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
    const call = opts.text ? shared<T>(`text:${path}`, () => getText(path) as Promise<unknown> as Promise<T>) : shared<T>(path, () => get<T>(path));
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
    return poll(opts.refresh, reload);
  }, [opts.refresh, path, reload]);

  // the render right after path changed but before the effect ran: use the cached data directly (undefined if none), do not show the previous path's data
  const data = state.path === path ? state.data : path === null ? undefined : (cache.get(path) as T | undefined);
  return { data, error: state.path === path ? state.error : undefined, loading: state.path === path ? state.loading : path !== null, reload };
}
