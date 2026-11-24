import { useState, useEffect, useRef, useCallback } from "react";

interface CacheEntry<T> {
  data: T;
  timestamp: number;
}

const STALE_MS = 300_000; // 5 minutes — attendance changes infrequently
const MAX_RETRIES = 3;
const RETRY_DELAY_MS = 1000;

const cache = new Map<string, CacheEntry<unknown>>();
const inflight = new Map<string, Promise<unknown>>();

function isFresh(key: string): boolean {
  const entry = cache.get(key);
  if (!entry) return false;
  return Date.now() - entry.timestamp < STALE_MS;
}

// Monotonic per-key generation. Bumping it on a forced refetch lets that
// refetch ignore (and not be clobbered by) older in-flight responses.
const generation = new Map<string, number>();

async function fetchAndCache<T>(
  key: string,
  fetcher: () => Promise<T>,
  force = false,
): Promise<T> {
  const existing = inflight.get(key);
  // An explicit refetch(force) must never reuse an in-flight promise: it
  // may have been started BEFORE the write the refetch exists to observe,
  // so resolving it would re-cache pre-write data as if it were fresh.
  // Non-forced callers (mount, freshness miss) still dedupe.
  if (existing && !force) return existing as Promise<T>;

  if (force) generation.set(key, (generation.get(key) ?? 0) + 1);
  const gen = generation.get(key) ?? 0;

  const promise = fetcher().then((data) => {
    if (inflight.get(key) === promise) inflight.delete(key);
    // Only the newest generation may write the cache — a late response
    // from an older request must not overwrite fresher data.
    if ((generation.get(key) ?? 0) === gen) {
      cache.set(key, { data, timestamp: Date.now() });
    }
    return data;
  }).catch((err) => {
    if (inflight.get(key) === promise) inflight.delete(key);
    throw err;
  });

  inflight.set(key, promise);
  return promise;
}

export function getCached<T>(key: string): T | undefined {
  return cache.get(key)?.data as T | undefined;
}

export function invalidateCache(key: string): void {
  cache.delete(key);
}

export function invalidateCacheStartingWith(prefix: string): void {
  for (const key of cache.keys()) {
    if (key.startsWith(prefix)) {
      cache.delete(key);
    }
  }
}

export interface CachedQueryResult<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  /** Resolves when this refetch's request settles. */
  refetch: () => Promise<void>;
}

export function useCachedQuery<T>(
  key: string,
  fetcher: () => Promise<T>,
): CachedQueryResult<T> {
  const cached = cache.get(key) as CacheEntry<T> | undefined;
  const [data, setData] = useState<T | null>(cached?.data ?? null);
  const [loading, setLoading] = useState(!cached);
  const [error, setError] = useState<string | null>(null);
  const mountedRef = useRef(true);
  const keyRef = useRef(key);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const hasDataRef = useRef(!!cached);
  const retryCountRef = useRef(0);

  const runFetch = useCallback(
    (force: boolean, isRetry = false): Promise<void> => {
      // Pin the key this request belongs to. If the hook has moved on to a
      // different key by the time it settles, its result must be dropped.
      const requestKey = key;
      // A new request supersedes any retry still queued from an older one.
      if (retryTimerRef.current) {
        clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
      if (!force && isFresh(key)) {
        const entry = cache.get(key) as CacheEntry<T> | undefined;
        if (entry) {
          setData(entry.data);
          setLoading(false);
          return Promise.resolve();
        }
      }

      if (!isRetry && !hasDataRef.current) setLoading(true);
      hasDataRef.current = true;

      return fetchAndCache(key, fetcher, force)
        .then((result) => {
          if (!mountedRef.current || requestKey !== keyRef.current) return;
          setData(result);
          setError(null);
          retryCountRef.current = 0;
        })
        .catch((err) => {
          if (!mountedRef.current || requestKey !== keyRef.current) return;
          const attempt = retryCountRef.current + 1;
          if (attempt < MAX_RETRIES) {
            retryCountRef.current = attempt;
            // Exponential backoff: 1s, 2s, 4s
            const delay = RETRY_DELAY_MS * Math.pow(2, attempt - 1);
            retryTimerRef.current = setTimeout(() => {
              retryTimerRef.current = null;
              void runFetch(true, true);
            }, delay);
            return;
          }
          setError(err instanceof Error ? err.message : "Request failed");
          retryCountRef.current = 0;
        })
        .finally(() => {
          if (mountedRef.current && requestKey === keyRef.current) setLoading(false);
        });
    },
    [key, fetcher],
  );

  useEffect(() => {
    mountedRef.current = true;
    // Sync before fetching so a response from the previous key is recognised
    // as stale even if it resolves during this very effect.
    keyRef.current = key;
    runFetch(false);
    return () => {
      mountedRef.current = false;
      if (retryTimerRef.current) {
        clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
    };
  }, [runFetch, key]);

  const refetch = useCallback((): Promise<void> => {
    retryCountRef.current = 0;
    return runFetch(true);
  }, [runFetch]);

  return { data, loading, error, refetch };
}
