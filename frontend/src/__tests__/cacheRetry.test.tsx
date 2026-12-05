import { afterEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';
import { useCachedQuery } from '../lib/useCachedQuery';

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('cached query retry policy', () => {
  it('does not retry a 401', async () => {
    const fetcher = vi.fn().mockRejectedValue({ status: 401 });
    const { result } = renderHook(() => useCachedQuery('retry-401', fetcher));
    await waitFor(() => expect(result.current.error).not.toBeNull());
    expect(fetcher).toHaveBeenCalledTimes(1);
  });

  it('retries a transient 503 with bounded attempts', async () => {
    vi.useFakeTimers();
    const fetcher = vi.fn().mockRejectedValue({ status: 503 });
    const { result } = renderHook(() => useCachedQuery('retry-503', fetcher));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10000);
    });
    expect(fetcher).toHaveBeenCalledTimes(2);
    expect(result.current.error).not.toBeNull();
  });
});
