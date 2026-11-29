import { describe, it, expect } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import {
  clearAllCachedQueries,
  invalidateCache,
  useCachedQuery,
} from '../lib/useCachedQuery';

/**
 * Cross-user stale data regression: mounted hooks copy cached data into local
 * React state. clearAllCachedQueries() must reset that state too, otherwise a
 * hook mounted for user A keeps showing A's data after an identity change.
 */
describe('useCachedQuery identity changes', () => {
  it('clears local data in mounted hooks and refetches on clearAllCachedQueries()', async () => {
    const key = 'identity-epoch-reset';
    invalidateCache(key);

    let resolveSecond!: (value: string) => void;
    const secondFetch = new Promise<string>((resolve) => {
      resolveSecond = resolve;
    });
    let call = 0;
    const fetcher = () => {
      call += 1;
      return call === 1 ? Promise.resolve('user-a-data') : secondFetch;
    };

    const { result } = renderHook(() => useCachedQuery(key, fetcher));
    await waitFor(() => expect(result.current.data).toBe('user-a-data'));

    // Simulate logout / signing in as a different user.
    await act(async () => {
      clearAllCachedQueries();
    });

    // Mounted hook must drop user A's data immediately, before the refetch.
    expect(result.current.data).toBeNull();
    expect(call).toBe(2);

    await act(async () => {
      resolveSecond('user-b-data');
    });
    await waitFor(() => expect(result.current.data).toBe('user-b-data'));
  });

  it('ignores a pre-clear response that resolves after the identity change', async () => {
    const key = 'identity-epoch-late-response';
    invalidateCache(key);

    let resolveOld!: (value: string) => void;
    const oldFetch = new Promise<string>((resolve) => {
      resolveOld = resolve;
    });
    let call = 0;
    const fetcher = () => {
      call += 1;
      return call === 1 ? oldFetch : Promise.resolve('new-data');
    };

    const { result } = renderHook(() => useCachedQuery(key, fetcher));
    await waitFor(() => expect(call).toBe(1));

    await act(async () => {
      clearAllCachedQueries();
    });
    await waitFor(() => expect(result.current.data).toBe('new-data'));

    // The previous user's late response must not overwrite the new one.
    await act(async () => {
      resolveOld('old-data');
    });
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(result.current.data).toBe('new-data');
  });
});
