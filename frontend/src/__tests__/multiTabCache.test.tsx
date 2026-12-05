import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, renderHook, waitFor } from '@testing-library/react';

class FakeChannel {
  static instances: FakeChannel[] = [];
  onmessage: ((event: MessageEvent) => void) | null = null;
  posted: unknown[] = [];
  name: string;
  constructor(name: string) {
    this.name = name;
    FakeChannel.instances.push(this);
  }
  postMessage(data: unknown) {
    this.posted.push(data);
  }
  close() {}
}

beforeEach(() => {
  vi.resetModules();
  FakeChannel.instances = [];
  vi.stubGlobal('BroadcastChannel', FakeChannel);
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
});

describe('multi-tab cache invalidation', () => {
  it('broadcasts a write invalidation and refetches on a remote one', async () => {
    const mod = await import('../lib/useCachedQuery');
    const fetcher = vi.fn().mockResolvedValue('v1');
    const { result } = renderHook(() => mod.useCachedQuery('multi-tab', fetcher));
    await waitFor(() => expect(result.current.data).toBe('v1'));

    mod.invalidateCache('multi-tab');
    const channel = FakeChannel.instances[0];
    expect(channel.posted).toContainEqual({ type: 'invalidate', key: 'multi-tab' });

    fetcher.mockResolvedValue('v2');
    act(() => {
      channel.onmessage?.({
        data: { type: 'invalidate', key: 'multi-tab' },
      } as MessageEvent);
    });
    await waitFor(() => expect(result.current.data).toBe('v2'));
    expect(fetcher).toHaveBeenCalledTimes(2);
  });

  it('clears the local cache when another tab logs out', async () => {
    const mod = await import('../lib/useCachedQuery');
    const fetcher = vi.fn().mockResolvedValue('secret');
    const { result } = renderHook(() => mod.useCachedQuery('private', fetcher));
    await waitFor(() => expect(result.current.data).toBe('secret'));

    // Creating the channel is lazy; any local invalidation opens it.
    mod.invalidateCache('other');
    const channel = FakeChannel.instances[0];
    act(() => {
      channel.onmessage?.({ data: { type: 'clear' } } as MessageEvent);
    });
    await waitFor(() => expect(result.current.data).toBeNull());
  });
});
