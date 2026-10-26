import { useEffect, useState } from "react";

/** One api call per mount: `{ data }` once it arrives, `{ error }` if it fails. */
export function useApi<T>(call: () => Promise<T>, deps: unknown[] = []): { data?: T; error?: string } {
  const [state, setState] = useState<{ data?: T; error?: string }>({});
  useEffect(() => {
    let live = true;
    setState({});
    call().then(
      (data) => live && setState({ data }),
      (e: Error) => live && setState({ error: e.message }),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}

/** Like useApi, but `reload()` asks again without first clearing what is shown
 *  (a table that changes after a write). */
export function useReloadable<T>(call: () => Promise<T>, deps: unknown[] = []): { data?: T; error?: string; reload: () => void } {
  const [n, setN] = useState(0);
  const [state, setState] = useState<{ data?: T; error?: string }>({});
  useEffect(() => {
    let live = true;
    call().then(
      (data) => live && setState({ data }),
      (e: Error) => live && setState((s) => ({ ...s, error: e.message })),
    );
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, n]);
  return { ...state, reload: () => setN((x) => x + 1) };
}
