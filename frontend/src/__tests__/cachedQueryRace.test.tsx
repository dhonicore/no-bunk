import { describe, it, expect } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { invalidateCache, useCachedQuery } from '../lib/useCachedQuery';

interface Deferred<T> {
  promise: Promise<T>;
  resolve: (value: T) => void;
}

function deferred<T>(): Deferred<T> {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => { resolve = r; });
  return { promise, resolve };
}

describe('useCachedQuery response races', () => {
  it('ignores an older same-key response that resolves after a newer one', async () => {
    const key = 'race-generation-guard';
    invalidateCache(key);

    const calls: Deferred<string>[] = [];
    const fetcher = () => {
      const d = deferred<string>();
      calls.push(d);
      return d.promise;
    };

    const { result } = renderHook(() => useCachedQuery(key, fetcher));

    await waitFor(() => expect(calls.length).toBe(1));
    await act(async () => { calls[0].resolve('v1'); });
    await waitFor(() => expect(result.current.data).toBe('v1'));

    // Two forced refetches: gen 2 and gen 3.
    await act(async () => { void result.current.refetch(); });
    await act(async () => { void result.current.refetch(); });
    await waitFor(() => expect(calls.length).toBe(3));

    // Newer response lands first, then the older one resolves late.
    await act(async () => { calls[2].resolve('fresh'); });
    await waitFor(() => expect(result.current.data).toBe('fresh'));
    await act(async () => { calls[1].resolve('stale'); });

    await new Promise((r) => setTimeout(r, 0));
    expect(result.current.data).toBe('fresh');
  });

  it('invalidateCache drops in-flight work so a later mount cannot reuse it', async () => {
    const key = 'race-invalidation';
    invalidateCache(key);

    const calls: Deferred<string>[] = [];
    const fetcher = () => {
      const d = deferred<string>();
      calls.push(d);
      return d.promise;
    };

    const { unmount } = renderHook(() => useCachedQuery(key, fetcher));
    await waitFor(() => expect(calls.length).toBe(1));
    invalidateCache(key);
    unmount();

    renderHook(() => useCachedQuery(key, fetcher));
    await waitFor(() => expect(calls.length).toBe(2));
  });
});
