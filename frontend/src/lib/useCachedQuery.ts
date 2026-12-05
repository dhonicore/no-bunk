import {
  useState,
  useEffect,
  useRef,
  useCallback,
  useSyncExternalStore,
} from "react";

interface CacheEntry<T> {
  data: T;
  timestamp: number;
}

interface FetchResult<T> {
  data: T;
  generation: number;
}

const STALE_MS = 300_000; // 5 minutes — attendance changes infrequently
const MAX_RETRIES = 2;
const RETRY_DELAY_MS = 1000;

/**
 * Retry only failures that can plausibly succeed on a second attempt.
 * Authentication, authorization and validation failures are definitive.
 */
function isRetryableQueryError(err: unknown): boolean {
  const status = (err as { status?: unknown } | null)?.status;
  if (typeof status !== "number") return true; // network/unknown
  return status === 0 || status === 408 || status === 429 || status >= 500;
}

function retryDelayMs(err: unknown, attempt: number): number {
  const requested = (err as { retryAfterMs?: unknown } | null)?.retryAfterMs;
  if (typeof requested === "number" && requested >= 0) return requested;
  const base = RETRY_DELAY_MS * Math.pow(2, attempt - 1);
  // Jitter avoids synchronized retries across tabs.
  return base + Math.floor(Math.random() * 250);
}

const cache = new Map<string, CacheEntry<unknown>>();
const inflight = new Map<string, Promise<FetchResult<unknown>>>();

// Cross-tab invalidation. Attendance writes and target changes in one tab
// must not leave another tab showing stale verdicts. BroadcastChannel is
// optional (older browsers/tests); the local cache still works without it.
const CACHE_CHANNEL = "nobunk-cache";
type CacheMessage =
  | { type: "invalidate"; key: string }
  | { type: "invalidate-prefix"; prefix: string }
  | { type: "clear" };

let channel: BroadcastChannel | null = null;
let remoteEpoch = 0;
const remoteListeners = new Set<() => void>();

function subscribeRemote(listener: () => void): () => void {
  remoteListeners.add(listener);
  return () => {
    remoteListeners.delete(listener);
  };
}

function getRemoteEpoch(): number {
  return remoteEpoch;
}

function bumpRemoteEpoch(): void {
  remoteEpoch += 1;
  for (const listener of remoteListeners) listener();
}

function getChannel(): BroadcastChannel | null {
  if (typeof BroadcastChannel === "undefined") return null;
  if (channel) return channel;
  try {
    channel = new BroadcastChannel(CACHE_CHANNEL);
  } catch {
    return null;
  }
  channel.onmessage = (event: MessageEvent<CacheMessage>) => {
    const message = event.data;
    if (!message) return;
    if (message.type === "invalidate") {
      invalidateCacheLocal(message.key);
      bumpRemoteEpoch();
    } else if (message.type === "invalidate-prefix") {
      invalidateCacheStartingWithLocal(message.prefix);
      bumpRemoteEpoch();
    } else if (message.type === "clear") {
      // The identity epoch reset already makes mounted hooks refetch.
      clearAllCachedQueriesLocal();
    }
  };
  return channel;
}

function broadcast(message: CacheMessage): void {
  getChannel()?.postMessage(message);
}

// Every cache key is scoped to the authenticated identity. Even if a caller
// forgets to clear the cache on logout, user A's response can never be read
// under user B's identity. "anonymous" is used before bootstrap / after logout.
let cacheIdentity = "anonymous";

export function setCacheIdentity(userId: string | null): void {
  const next = userId || "anonymous";
  if (next === cacheIdentity) return;
  cacheIdentity = next;
  clearAllCachedQueries();
}

function scoped(key: string): string {
  return `${cacheIdentity}|${key}`;
}

// Monotonic per-key generation. A forced refetch bumps it so a stale
// in-flight response can never overwrite newer data — in the shared cache
// OR in a mounted hook's local state.
const generation = new Map<string, number>();

// Identity epoch: bumped whenever user-scoped caches are flushed (logout or a
// identity change). Clearing module maps alone cannot reach mounted hooks that
// already copied data into useState, so they subscribe to this epoch and reset
// their local state when it changes.
let identityEpoch = 0;
const identityListeners = new Set<() => void>();

function subscribeIdentity(listener: () => void): () => void {
  identityListeners.add(listener);
  return () => {
    identityListeners.delete(listener);
  };
}

function getIdentityEpoch(): number {
  return identityEpoch;
}

function bumpIdentityEpoch(): void {
  identityEpoch += 1;
  for (const listener of identityListeners) listener();
}

function isFresh(key: string): boolean {
  const entry = cache.get(key);
  if (!entry) return false;
  return Date.now() - entry.timestamp < STALE_MS;
}

function bumpGeneration(key: string): number {
  const next = (generation.get(key) ?? 0) + 1;
  generation.set(key, next);
  return next;
}

async function fetchAndCache<T>(
  key: string,
  fetcher: () => Promise<T>,
  force = false,
  writeToCache = true,
): Promise<FetchResult<T>> {
  const existing = inflight.get(key) as Promise<FetchResult<T>> | undefined;
  // An explicit refetch(force) must never reuse an in-flight promise: it may
  // have started BEFORE the write the refetch exists to observe.
  if (existing && !force) return existing;

  const gen = force ? bumpGeneration(key) : (generation.get(key) ?? 0);

  const promise: Promise<FetchResult<T>> = fetcher().then((data) => {
    if (inflight.get(key) === promise) inflight.delete(key);
    // Only write into the identity that started the request.
    if (writeToCache && (generation.get(key) ?? 0) === gen
        && key.startsWith(`${cacheIdentity}|`)) {
      cache.set(key, { data, timestamp: Date.now() });
    }
    return { data, generation: gen };
  }).catch((err) => {
    if (inflight.get(key) === promise) inflight.delete(key);
    throw err;
  });

  inflight.set(key, promise);
  return promise;
}

export function getCached<T>(key: string): T | undefined {
  return cache.get(scoped(key))?.data as T | undefined;
}

export function invalidateCache(key: string): void {
  invalidateCacheLocal(key);
  broadcast({ type: "invalidate", key });
}

function invalidateCacheLocal(key: string): void {
  const cacheKey = scoped(key);
  cache.delete(cacheKey);
  // Drop any pre-write request too: a non-forced mount after invalidation
  // must not resurrect stale data as if it were fresh.
  inflight.delete(cacheKey);
  bumpGeneration(cacheKey);
}

export function invalidateCacheStartingWith(prefix: string): void {
  invalidateCacheStartingWithLocal(prefix);
  broadcast({ type: "invalidate-prefix", prefix });
}

function invalidateCacheStartingWithLocal(prefix: string): void {
  const scopedPrefix = `${cacheIdentity}|${prefix}`;
  for (const key of [...cache.keys(), ...inflight.keys()]) {
    if (key.startsWith(scopedPrefix)) {
      cache.delete(key);
      inflight.delete(key);
      bumpGeneration(key);
    }
  }
}

/** Called on logout / identity change so user A's data never reaches user B. */
export function clearAllCachedQueries(): void {
  clearAllCachedQueriesLocal();
  broadcast({ type: "clear" });
}

function clearAllCachedQueriesLocal(): void {
  for (const key of [...cache.keys(), ...inflight.keys()]) {
    cache.delete(key);
    inflight.delete(key);
    // Bump rather than clear: a response already in flight must stay guarded
    // so it cannot repopulate the cache after the identity change.
    bumpGeneration(key);
  }
  bumpIdentityEpoch(); // mounted hooks drop local state and refetch
}

export interface CachedQueryResult<T> {
  data: T | null;
  loading: boolean;
  error: string | null;
  /** True when the last refresh failed but previously loaded data is shown. */
  stale: boolean;
  /** Resolves when this refetch's request settles. */
  refetch: () => Promise<void>;
}

export function useCachedQuery<T>(
  key: string,
  fetcher: () => Promise<T>,
): CachedQueryResult<T> {
  const epoch = useSyncExternalStore(subscribeIdentity, getIdentityEpoch);
  const remote = useSyncExternalStore(subscribeRemote, getRemoteEpoch);
  const cacheKey = scoped(key);
  const cached = cache.get(cacheKey) as CacheEntry<T> | undefined;
  const [data, setData] = useState<T | null>(cached?.data ?? null);
  const [loading, setLoading] = useState(!cached);
  const [error, setError] = useState<string | null>(null);
  const [stale, setStale] = useState(false);
  const mountedRef = useRef(true);
  const keyRef = useRef(cacheKey);
  const prevKeyRef = useRef(cacheKey);
  const prevEpochRef = useRef(epoch);
  const prevRemoteRef = useRef(remote);
  const retryTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const hasDataRef = useRef(!!cached);
  const retryCountRef = useRef(0);
  // Keep the effect keyed on the cache key, not on the fetcher's identity:
  // callers often pass a fresh closure each render, which would otherwise
  // re-run the effect (and refetch) on every render.
  const fetcherRef = useRef(fetcher);

  const runFetch = useCallback(
    (force: boolean, isRetry = false, writeToCache = true): Promise<void> => {
      const requestKey = cacheKey;
      if (retryTimerRef.current) {
        clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
      if (!force && isFresh(cacheKey)) {
        const entry = cache.get(cacheKey) as CacheEntry<T> | undefined;
        if (entry) {
          setData(entry.data);
          setLoading(false);
          return Promise.resolve();
        }
      }

      if (!isRetry && !hasDataRef.current) setLoading(true);
      hasDataRef.current = true;

      const pending = fetchAndCache<T>(
        cacheKey,
        () => fetcherRef.current(),
        force,
        writeToCache,
      );
      // fetchAndCache bumps the generation synchronously for forced calls.
      const requestGen = generation.get(cacheKey) ?? 0;
      const isCurrent = () =>
        mountedRef.current &&
        requestKey === keyRef.current &&
        (generation.get(cacheKey) ?? 0) === requestGen;

      return pending
        .then((result) => {
          if (!isCurrent()) return;
          setData(result.data);
          setError(null);
          setStale(false);
          retryCountRef.current = 0;
        })
        .catch((err) => {
          if (!isCurrent()) return;
          const attempt = retryCountRef.current + 1;
          if (attempt < MAX_RETRIES && isRetryableQueryError(err)) {
            retryCountRef.current = attempt;
            const delay = retryDelayMs(err, attempt);
            retryTimerRef.current = setTimeout(() => {
              retryTimerRef.current = null;
              void runFetch(true, true);
            }, delay);
            return;
          }
          setError(err instanceof Error ? err.message : "Request failed");
          // Keep the last known payload visible, but mark it stale so the UI
          // can suppress time-sensitive advice and offer an explicit retry.
          setStale(hasDataRef.current);
          retryCountRef.current = 0;
        })
        .finally(() => {
          if (isCurrent()) setLoading(false);
        });
    },
    [cacheKey],
  );

  useEffect(() => {
    fetcherRef.current = fetcher;
  }, [fetcher]);

  useEffect(() => {
    mountedRef.current = true;
    const identityChanged = prevEpochRef.current !== epoch;
    const keyChanged = prevKeyRef.current !== cacheKey;
    // A key change or an identity change must not keep stale data/loading/
    // retry state. On an identity change the shared cache was just flushed,
    // so there is no entry to reuse — user A's data must never reach user B.
    if (keyChanged || identityChanged) {
      const entry = identityChanged
        ? undefined
        : (cache.get(cacheKey) as CacheEntry<T> | undefined);
      setData(entry?.data ?? null);
      setLoading(!entry);
      setError(null);
      setStale(false);
      hasDataRef.current = !!entry;
      retryCountRef.current = 0;
      prevKeyRef.current = cacheKey;
      prevEpochRef.current = epoch;
    }
    // Sync before fetching so a response from the previous key/identity is
    // recognised as stale even if it resolves during this very effect.
    keyRef.current = cacheKey;
    // An identity reset must not repopulate the cache that was just flushed —
    // a reviewer of that cache (or a newly mounted hook) must see a clean slate.
    runFetch(false, false, !identityChanged);
    return () => {
      mountedRef.current = false;
      if (retryTimerRef.current) {
        clearTimeout(retryTimerRef.current);
        retryTimerRef.current = null;
      }
    };
  }, [runFetch, cacheKey, epoch]);

  // A write in another tab invalidated this key. The local cache entry was
  // already dropped by the channel handler; refetch authoritative state.
  useEffect(() => {
    if (prevRemoteRef.current === remote) return;
    prevRemoteRef.current = remote;
    void runFetch(true);
  }, [remote, runFetch]);

  const refetch = useCallback((): Promise<void> => {
    retryCountRef.current = 0;
    return runFetch(true);
  }, [runFetch]);

  return { data, loading, error, stale, refetch };
}
