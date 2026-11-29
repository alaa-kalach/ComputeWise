// Load something once (and again on reload()). Keeps pages free of loading/error plumbing.
//
// With { refreshEveryMs } the data also refreshes quietly in the background: when the window
// gets focus again, and every refreshEveryMs while the page is visible. So a dashboard shows
// changes made by someone else (a professor's revoke, a new key) without a manual refresh.
// A failed background refresh keeps the data already shown.

import { useCallback, useEffect, useRef, useState } from "react";

export interface Async<T> {
  data: T | undefined;
  error: Error | undefined;
  loading: boolean;
  reload: () => Promise<void>;
}

export interface AsyncOptions {
  refreshEveryMs?: number;
}

export function useAsync<T>(fn: () => Promise<T>, deps: unknown[] = [], options: AsyncOptions = {}): Async<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<Error>();
  const [loading, setLoading] = useState(true);
  const live = useRef(true);
  const inFlight = useRef(false);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  const run = useCallback(fn, deps);

  const reload = useCallback(async () => {
    setLoading(true);
    try {
      const value = await run();
      if (live.current) {
        setData(value);
        setError(undefined);
      }
    } catch (e) {
      if (live.current) setError(e instanceof Error ? e : new Error(String(e)));
    } finally {
      if (live.current) setLoading(false);
    }
  }, [run]);

  useEffect(() => {
    live.current = true;
    void reload();
    return () => {
      live.current = false;
    };
  }, [reload]);

  const { refreshEveryMs } = options;
  useEffect(() => {
    if (!refreshEveryMs) return;
    const quiet = async () => {
      if (inFlight.current || document.visibilityState !== "visible") return;
      inFlight.current = true;
      try {
        const value = await run();
        if (live.current) {
          setData(value);
          setError(undefined);
        }
      } catch {
        // keep what is on screen; the next refresh or a reload() tries again
      } finally {
        inFlight.current = false;
      }
    };
    const timer = window.setInterval(quiet, refreshEveryMs);
    const onVisible = () => void quiet();
    window.addEventListener("focus", onVisible);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", onVisible);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [run, refreshEveryMs]);

  return { data, error, loading, reload };
}
