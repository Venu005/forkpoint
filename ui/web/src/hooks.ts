import { useCallback, useEffect, useRef, useState } from "react";

import { parseHash, type Route } from "./format";

export function useHashRoute(): Route {
  const [route, setRoute] = useState(() => parseHash(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parseHash(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}

export interface Loaded<T> {
  data: T | undefined;
  error: string | undefined;
  loading: boolean;
  reload: () => void;
}

/**
 * Load data with `load`, re-running when `key` changes. With `pollMs`, reload on that
 * interval while `shouldPoll(data)` is true (e.g. while a run is still going).
 */
export function useLoad<T>(
  load: () => Promise<T>,
  key: string,
  options: { pollMs?: number; shouldPoll?: (data: T) => boolean } = {},
): Loaded<T> {
  const [data, setData] = useState<T>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(true);
  const loadRef = useRef(load);
  loadRef.current = load;
  const { pollMs, shouldPoll } = options;

  const run = useCallback(async () => {
    try {
      const result = await loadRef.current();
      setData(result);
      setError(undefined);
      return result;
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : String(exc));
      return undefined;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    let cancelled = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    setLoading(true);
    setData(undefined);
    const tick = async () => {
      const result = await run();
      if (cancelled || !pollMs) return;
      if (result === undefined || !shouldPoll || shouldPoll(result)) {
        timer = setTimeout(() => void tick(), pollMs);
      }
    };
    void tick();
    return () => {
      cancelled = true;
      if (timer) clearTimeout(timer);
    };
    // `shouldPoll` is intentionally not a dependency: callers pass inline functions.
  }, [key, pollMs, run]);

  return { data, error, loading, reload: () => void run() };
}
