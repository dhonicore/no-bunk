import { describe, it, expect, vi, afterEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { AuthProvider } from '../lib/auth';
import { ProtectedRoute } from '../components/auth/ProtectedRoute';

/**
 * Regression: onboarded=true MUST land on /dashboard, never /onboarding.
 *
 * Root cause of the production redirect was that fetchProfile failed
 * (SPA rewrite intercepted the API call), the catch block set
 * onboarded: false, and ProtectedRoute sent the user to /onboarding
 * despite their DB row having onboarded: true.
 */

const SESSION = {
  access_token: 'fake-jwt',
  user: { id: 'user-1', email: 'user@example.com' },
};

vi.mock('../lib/supabase', () => ({
  supabase: {
    auth: {
      onAuthStateChange: vi.fn((cb: (...args: unknown[]) => void) => {
        // Fire INITIAL_SESSION asynchronously (mirrors real Supabase behaviour)
        Promise.resolve().then(() => cb('INITIAL_SESSION', SESSION));
        return { data: { subscription: { unsubscribe: vi.fn() } } };
      }),
      signOut: vi.fn(async () => ({})),
    },
  },
}));

function mockFetchMe(status: number, body: unknown) {
  globalThis.fetch = vi.fn(async () =>
    new Response(typeof body === 'string' ? body : JSON.stringify(body), {
      status,
      headers: { 'Content-Type': 'application/json' },
    }),
  ) as unknown as typeof fetch;
}

function Dashboard() {
  return <div data-testid="dashboard">Dashboard</div>;
}
function Onboarding() {
  return <div data-testid="onboarding">Onboarding</div>;
}

function renderDashboard() {
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={['/dashboard']}>
        <Routes>
          <Route path="/dashboard" element={<ProtectedRoute><Dashboard /></ProtectedRoute>} />
          <Route path="/onboarding" element={<Onboarding />} />
        </Routes>
      </MemoryRouter>
    </AuthProvider>,
  );
}

describe('onboarded routing', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('onboarded=true shows dashboard', async () => {
    mockFetchMe(200, {
      id: 'user-1',
      name: 'Test User',
      email: 'user@example.com',
      onboarded: true,
    });
    renderDashboard();

    await waitFor(() =>
      expect(screen.getByTestId('dashboard')).toBeInTheDocument(),
    );
    expect(screen.queryByTestId('onboarding')).not.toBeInTheDocument();
  });

  it('onboarded=false redirects to onboarding', async () => {
    mockFetchMe(200, {
      id: 'user-1',
      name: 'Test User',
      email: 'user@example.com',
      onboarded: false,
    });
    renderDashboard();

    await waitFor(() =>
      expect(screen.getByTestId('onboarding')).toBeInTheDocument(),
    );
    expect(screen.queryByTestId('dashboard')).not.toBeInTheDocument();
  });

  it('fetchProfile 500 degrades to onboarded=false (onboarding)', async () => {
    mockFetchMe(500, { detail: 'Internal Server Error' });
    renderDashboard();

    await waitFor(() =>
      expect(screen.getByTestId('onboarding')).toBeInTheDocument(),
    );
  });
});
