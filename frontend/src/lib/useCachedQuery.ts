import { useState, useEffect, useRef, useCallback } from "react";

interface CacheEntry<T> {
  data: T;
  timestamp: number;
}

const STALE_MS = 300_000; // 5 minutes — attendance changes infrequently

const cache = new Map<string, CacheEntry<unknown>>();
const inflight = new Map<string, Promise<unknown>>();

function isFresh(key: string): boolean {
  const entry = cache.get(key);
  if (!entry) return false;
  return Date.now() - entry.timestamp < STALE_MS;
}

async function fetchAndCache<T>(key: string, fetcher: () => Promise<T>): Promise<T> {
  const existing = inflight.get(key);
  if (existing) return existing as Promise<T>;

  const promise = fetcher().then((data) => {
    cache.set(key, { data, timestamp: Date.now() });
    inflight.delete(key);
    return data;
  }).catch((err) => {
    inflight.delete(key);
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

export interface CachedQueryResult<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  refetch: () => void;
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
  const hasDataRef = useRef(!!cached);

  const runFetch = useCallback(
    (force: boolean) => {
      if (!force && isFresh(key)) {
        const entry = cache.get(key) as CacheEntry<T> | undefined;
        if (entry) {
          setData(entry.data);
          setLoading(false);
          return;
        }
      }

      if (!hasDataRef.current) setLoading(true);
      hasDataRef.current = true;
      fetchAndCache(key, fetcher)
        .then((result) => {
          if (!mountedRef.current) return;
          setData(result);
          setError(null);
        })
        .catch((err) => {
          if (!mountedRef.current) return;
          setError(err instanceof Error ? err.message : "Request failed");
        })
        .finally(() => {
          if (mountedRef.current) setLoading(false);
        });
    },
    [key, fetcher],
  );

  useEffect(() => {
    mountedRef.current = true;
    runFetch(false);
    return () => {
      mountedRef.current = false;
    };
  }, [runFetch]);

  const refetch = useCallback(() => runFetch(true), [runFetch]);

  return { data, loading, error, refetch };
}
