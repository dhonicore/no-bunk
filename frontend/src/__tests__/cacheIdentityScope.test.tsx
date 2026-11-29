import { act, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import {
  clearAllCachedQueries,
  getCached,
  setCacheIdentity,
  useCachedQuery,
} from '../lib/useCachedQuery';

afterEach(() => {
  setCacheIdentity(null);
  clearAllCachedQueries();
});

describe('identity-scoped API cache (M5)', () => {
  it('drops user A data and refetches under user B on identity change', async () => {
    let payload = 'A-DATA';
    setCacheIdentity('user-a');
    const hook = renderHook(() =>
      useCachedQuery('dashboard', async () => payload),
    );
    await waitFor(() => expect(hook.result.current.data).toBe('A-DATA'));
    expect(getCached('dashboard')).toBe('A-DATA');

    act(() => {
      payload = 'B-DATA';
      setCacheIdentity('user-b');
    });
    expect(hook.result.current.data).toBeNull();
    expect(getCached('dashboard')).toBeUndefined();
    await waitFor(() => expect(hook.result.current.data).toBe('B-DATA'));
    hook.unmount();
  });

  it('does not write a late user A response into user B bucket', async () => {
    let called = false;
    let resolveA: (value: string) => void = () => {};
    const fetcherA = () => {
      called = true;
      return new Promise<string>((resolve) => { resolveA = resolve; });
    };
    setCacheIdentity('user-a');
    const a = renderHook(() => useCachedQuery('profile', fetcherA));
    await waitFor(() => expect(called).toBe(true));

    act(() => setCacheIdentity('user-b'));
    await act(async () => {
      resolveA('A-DATA');
      await Promise.resolve();
    });
    expect(getCached('profile')).toBeUndefined();
    a.unmount();
  });

  it('clears back to the anonymous bucket on logout', async () => {
    setCacheIdentity('user-a');
    const hook = renderHook(() => useCachedQuery('profile', async () => 'A'));
    await waitFor(() => expect(hook.result.current.data).toBe('A'));

    act(() => setCacheIdentity(null));
    expect(getCached('profile')).toBeUndefined();
    expect(hook.result.current.data).toBeNull();
    hook.unmount();
  });
});
