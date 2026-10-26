import { useEffect, useState } from "react";

/** Like useApi, but asks again every `ms` while `more(data)` says so (a job
 *  that is still queued or running). */
export function usePoll<T>(call: () => Promise<T>, ms: number, more: (data: T) => boolean, deps: unknown[] = []): { data?: T; error?: string } {
  const [state, setState] = useState<{ data?: T; error?: string }>({});
  useEffect(() => {
    let live = true;
    let timer: number | undefined;
    const tick = () =>
      call().then(
        (data) => {
          if (!live) return;
          setState({ data });
          if (more(data)) timer = window.setTimeout(tick, ms);
        },
        (e: Error) => live && setState({ error: e.message }),
      );
    setState({});
    tick();
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}
