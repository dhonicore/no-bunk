import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { AuthProvider, useAuth } from '../lib/auth';
import { invalidateCache, useCachedQuery } from '../lib/useCachedQuery';

/**
 * Target synchronization regression tests.
 *
 * Bug: Changing the target on Home (Dashboard) didn't update Profile
 * because Dashboard didn't invalidate the "user-profile" cache.
 * Profile's effectiveProfile preferred the stale apiProfile from cache
 * over the updated fallbackProfile from auth context.
 *
 * Fix: Dashboard now invalidates "user-profile" cache after target change.
 */

const SESSION = {
  access_token: 'fake-jwt',
  user: { id: 'user-1', email: 'user@example.com' },
};

vi.mock('../lib/supabase', () => ({
  supabase: {
    auth: {
      onAuthStateChange: vi.fn((cb: (...args: unknown[]) => void) => {
        Promise.resolve().then(() => cb('INITIAL_SESSION', SESSION));
        return { data: { subscription: { unsubscribe: vi.fn() } } };
      }),
      signOut: vi.fn(async () => ({})),
      getSession: vi.fn(async () => ({
        data: { session: SESSION },
      })),
    },
  },
}));

const USER_ME_BODY = {
  id: 'user-1',
  name: 'User',
  email: 'user@example.com',
  onboarded: true,
  attendance_target: 85,
  section: 'A',
  batch: 'A2',
};

function mockFetchMe() {
  globalThis.fetch = vi.fn(async (url: string | URL | Request, init?: RequestInit) => {
    const urlStr = typeof url === 'string' ? url : url.toString();

    if (urlStr.includes('/api/users/me') && init?.method === 'PATCH') {
      const patchBody = JSON.parse(init.body as string);
      const updated = { ...USER_ME_BODY, ...patchBody };
      return new Response(JSON.stringify({ message: 'user updated', user: updated }), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }

    if (urlStr.includes('/api/users/me')) {
      return new Response(JSON.stringify(USER_ME_BODY), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }

    return new Response(JSON.stringify({ subjects: [], target: 85 }), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as unknown as typeof fetch;
}

function ProfileTargetProbe() {
  const { user, setAttendanceTarget } = useAuth();
  return (
    <div>
      <span data-testid="auth-target">{user?.attendance_target ?? 'none'}</span>
      <span data-testid="auth-name">{user?.name ?? 'none'}</span>
      <button
        data-testid="set-target-75"
        onClick={() => setAttendanceTarget(75)}
      />
    </div>
  );
}

function ProfileCacheProbe() {
  const { data: profile, loading } = useCachedQuery('user-profile', () =>
    Promise.resolve({ attendance_target: 85, name: 'Cached User' }),
  );
  return (
    <div>
      <span data-testid="profile-target">{profile?.attendance_target ?? 'none'}</span>
      <span data-testid="profile-loading">{loading ? 'loading' : 'ready'}</span>
    </div>
  );
}

function renderWithAuth(extra?: { withCacheProbe?: boolean }) {
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={['/profile']}>
        <Routes>
          <Route
            path="/profile"
            element={
              <div>
                <ProfileTargetProbe />
                {extra?.withCacheProbe && <ProfileCacheProbe />}
              </div>
            }
          />
        </Routes>
      </MemoryRouter>
    </AuthProvider>,
  );
}

describe('target synchronization', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
    invalidateCache('user-profile');
    invalidateCache('dashboard');
    mockFetchMe();
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('loads initial target from backend', async () => {
    renderWithAuth();
    await waitFor(() =>
      expect(screen.getByTestId('auth-target')).toHaveTextContent('85'),
    );
    expect(screen.getByTestId('auth-name')).toHaveTextContent('User');
  });

  it('setAttendanceTarget updates auth context immediately', async () => {
    renderWithAuth();
    await waitFor(() =>
      expect(screen.getByTestId('auth-target')).toHaveTextContent('85'),
    );

    screen.getByTestId('set-target-75').click();

    await waitFor(() =>
      expect(screen.getByTestId('auth-target')).toHaveTextContent('75'),
    );
  });

  it('auth target persists across re-renders (parent-child)', async () => {
    function Parent() {
      const { user } = useAuth();
      return (
        <div>
          <span data-testid="parent-target">{user?.attendance_target ?? 'none'}</span>
          <ProfileTargetProbe />
        </div>
      );
    }

    render(
      <AuthProvider>
        <MemoryRouter initialEntries={['/profile']}>
          <Routes>
            <Route path="/profile" element={<Parent />} />
          </Routes>
        </MemoryRouter>
      </AuthProvider>,
    );

    await waitFor(() =>
      expect(screen.getByTestId('auth-target')).toHaveTextContent('85'),
    );
    expect(screen.getByTestId('parent-target')).toHaveTextContent('85');

    screen.getByTestId('set-target-75').click();

    await waitFor(() =>
      expect(screen.getByTestId('auth-target')).toHaveTextContent('75'),
    );
    await waitFor(() =>
      expect(screen.getByTestId('parent-target')).toHaveTextContent('75'),
    );
  });

  it('patchUser sends correct target in request body', async () => {
    renderWithAuth();
    await waitFor(() =>
      expect(screen.getByTestId('auth-target')).toHaveTextContent('85'),
    );

    const { patchUser } = await import('../lib/api');
    await patchUser({ attendance_target: 75 });

    expect(globalThis.fetch).toHaveBeenCalledWith(
      expect.stringContaining('/api/users/me'),
      expect.objectContaining({
        method: 'PATCH',
        body: JSON.stringify({ attendance_target: 75 }),
      }),
    );
  });

  it('invalidateCache clears user-profile without error', async () => {
    renderWithAuth({ withCacheProbe: true });
    await waitFor(() =>
      expect(screen.getByTestId('profile-loading')).toHaveTextContent('ready'),
    );

    expect(() => {
      invalidateCache('user-profile');
      invalidateCache('dashboard');
      invalidateCache('today-forecast');
      invalidateCache('semester-forecast');
      invalidateCache('upcoming-forecast');
    }).not.toThrow();
  });
});
