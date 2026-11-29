import { describe, it, expect, vi, afterEach } from 'vitest';
import { act, render, renderHook, screen, waitFor } from '@testing-library/react';
import { AuthProvider, useAuthActions, useAuthState } from '../lib/auth';
import { getCached, invalidateCache, useCachedQuery } from '../lib/useCachedQuery';

const h = vi.hoisted(() => ({
  callback: null as null | ((event: string, session: unknown) => void | Promise<void>),
}));

const SESSION = {
  access_token: 'fake-jwt',
  user: { id: 'user-1', email: 'user@example.com' },
};

vi.mock('../lib/supabase', () => ({
  supabase: {
    auth: {
      onAuthStateChange: vi.fn((cb: (event: string, session: unknown) => void) => {
        h.callback = cb;
        return { data: { subscription: { unsubscribe: vi.fn() } } };
      }),
      signOut: vi.fn(async () => ({})),
      signInWithOAuth: vi.fn(),
      getSession: vi.fn(async () => ({ data: { session: null } })),
    },
  },
}));

function Probe() {
  const { status, user } = useAuthState();
  return <div data-testid="probe">{status}:{String(user?.onboarded)}</div>;
}

function mockFetch(responses: Array<{ status: number; body: unknown }>) {
  let i = 0;
  const spy = vi.fn(async () => {
    const r = responses[Math.min(i++, responses.length - 1)];
    return new Response(JSON.stringify(r.body), {
      status: r.status,
      headers: { 'Content-Type': 'application/json' },
    });
  });
  globalThis.fetch = spy as unknown as typeof fetch;
  return spy;
}

describe('auth bootstrap profile fetch', () => {
  const originalFetch = globalThis.fetch;
  afterEach(() => {
    globalThis.fetch = originalFetch;
    vi.restoreAllMocks();
    h.callback = null;
  });

  it('a trailing SIGNED_IN retries a failed bootstrap profile fetch', async () => {
    const fetchSpy = mockFetch([
      { status: 500, body: { detail: 'cold start' } },
      { status: 200, body: { onboarded: true, name: 'Real', email: 'user@example.com', section: 'A', batch: 'A2', attendance_target: 85 } },
    ]);
    render(<AuthProvider><Probe /></AuthProvider>);

    await act(async () => { await h.callback?.('INITIAL_SESSION', SESSION); });
    await waitFor(() => expect(screen.getByTestId('probe')).toHaveTextContent('authenticated:false'));
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    await act(async () => { await h.callback?.('SIGNED_IN', SESSION); });
    await waitFor(() => expect(screen.getByTestId('probe')).toHaveTextContent('authenticated:true'));
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });

  it('does not duplicate the fetch while one is still in flight', async () => {
    let resolveFirst!: (r: Response) => void;
    const first = new Promise<Response>((r) => { resolveFirst = r; });
    const fetchSpy = vi.fn()
      .mockReturnValueOnce(first)
      .mockResolvedValue(new Response(JSON.stringify({ onboarded: true }), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      }));
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    render(<AuthProvider><Probe /></AuthProvider>);
    await act(async () => { void h.callback?.('INITIAL_SESSION', SESSION); });
    await act(async () => { await h.callback?.('SIGNED_IN', SESSION); });
    expect(fetchSpy).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveFirst(new Response(JSON.stringify({ onboarded: true }), {
        status: 200, headers: { 'Content-Type': 'application/json' },
      }));
      await first;
    });
    await waitFor(() => expect(screen.getByTestId('probe')).toHaveTextContent('authenticated:true'));
  });

  it('clears cached queries on logout', async () => {
    mockFetch([{ status: 200, body: { onboarded: false } }]);
    const key = 'logout-cache-clear';
    invalidateCache(key);
    const cached = renderHook(() => useCachedQuery(key, async () => 'user-a-data'));
    await waitFor(() => expect(cached.result.current.data).toBe('user-a-data'));

    const actions = renderHook(() => useAuthActions(), { wrapper: AuthProvider });
    await act(async () => { await actions.result.current.logout(); });
    expect(getCached(key)).toBeUndefined();
  });

  it('processes a sign-in after logout (signingOut is reset)', async () => {
    const fetchSpy = mockFetch([
      { status: 200, body: { onboarded: true, name: 'A', email: 'a@example.com', section: 'A', batch: 'A2', attendance_target: 85 } },
      { status: 200, body: { onboarded: false, name: 'B', email: 'b@example.com', section: 'A', batch: 'A2', attendance_target: 85 } },
    ]);

    function ProbeWithLogout() {
      const { status, user } = useAuthState();
      const { logout } = useAuthActions();
      return (
        <>
          <div data-testid="probe">{status}:{String(user?.onboarded)}</div>
          <button onClick={() => void logout()}>Sign out</button>
        </>
      );
    }

    render(<AuthProvider><ProbeWithLogout /></AuthProvider>);
    await act(async () => { await h.callback?.('INITIAL_SESSION', SESSION); });
    await waitFor(() => expect(screen.getByTestId('probe')).toHaveTextContent('authenticated:true'));

    await act(async () => { screen.getByRole('button', { name: 'Sign out' }).click(); });
    await waitFor(() => expect(screen.getByTestId('probe')).toHaveTextContent('unauthenticated'));
    await act(async () => { await h.callback?.('SIGNED_IN', SESSION); });
    await waitFor(() => expect(fetchSpy).toHaveBeenCalledTimes(2));
  });

  it('ignores a slower profile response from a previous identity', async () => {
    let resolveOld!: (r: Response) => void;
    const oldResponse = new Promise<Response>((r) => { resolveOld = r; });
    const profile = (name: string) => new Response(JSON.stringify({
      onboarded: name === 'old', name, email: `${name}@example.com`,
      section: 'A', batch: 'A2', attendance_target: 85,
    }), { status: 200, headers: { 'Content-Type': 'application/json' } });

    const fetchSpy = vi.fn()
      .mockReturnValueOnce(oldResponse)
      .mockResolvedValueOnce(profile('new'));
    globalThis.fetch = fetchSpy as unknown as typeof fetch;

    render(<AuthProvider><Probe /></AuthProvider>);
    await act(async () => { void h.callback?.('INITIAL_SESSION', SESSION); });
    const newerSession = { access_token: 'new-jwt', user: { id: 'user-2', email: 'new@example.com' } };
    await act(async () => { await h.callback?.('SIGNED_IN', newerSession); });

    await act(async () => {
      resolveOld(profile('old'));
      await oldResponse;
    });
    await waitFor(() => expect(screen.getByTestId('probe')).toHaveTextContent('authenticated:false'));
    expect(fetchSpy).toHaveBeenCalledTimes(2);
  });
});
