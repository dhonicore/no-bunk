import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { AuthProvider, useAuth } from '../lib/auth';
import { AccountIssue } from '../pages/AccountIssue';
import { ApiError } from '../lib/api';

/**
 * Account-conflict flow:
 * backend 409 (email registered to a different record) must surface the
 * AccountIssue screen — never silently dump the user into onboarding.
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

function Probe() {
  const { status, user, conflict } = useAuth();
  return (
    <div>
      <span data-testid="status">{status}</span>
      <span data-testid="onboarded">{String(user?.onboarded ?? 'none')}</span>
      <span data-testid="conflict">{conflict ?? 'none'}</span>
    </div>
  );
}

function renderWithAuth(initialPath = '/probe') {
  return render(
    <AuthProvider>
      <MemoryRouter initialEntries={[initialPath]}>
        <Routes>
          <Route path="/probe" element={<Probe />} />
          <Route path="/account-issue" element={<AccountIssue />} />
        </Routes>
      </MemoryRouter>
    </AuthProvider>,
  );
}

describe('account conflict (HTTP 409)', () => {
  beforeEach(() => {
    vi.restoreAllMocks();
  });

  it('sets conflict state and keeps the user out of onboarding flow', async () => {
    mockFetchMe(409, { detail: 'This login\u2019s email is already registered.' });
    renderWithAuth();

    await waitFor(() =>
      expect(screen.getByTestId('status')).toHaveTextContent('authenticated'),
    );
    expect(screen.getByTestId('onboarded')).toHaveTextContent('false');
    expect(screen.getByTestId('conflict')).toHaveTextContent('already registered');
  });

  it('renders the AccountIssue screen without the raw backend detail', async () => {
    mockFetchMe(409, { detail: 'Merge required. secret_internal_table' });
    renderWithAuth('/account-issue');

    await waitFor(() =>
      expect(screen.getByText(/already registered/)).toBeInTheDocument(),
    );
    expect(screen.queryByText(/Merge required|secret_internal_table/)).not.toBeInTheDocument();
    expect(screen.getByText('Account issue')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeInTheDocument();
  });

  it('clears conflict on a successful profile fetch', async () => {
    mockFetchMe(200, {
      id: 'user-1',
      name: 'User',
      email: 'user@example.com',
      onboarded: true,
    });
    renderWithAuth();

    await waitFor(() =>
      expect(screen.getByTestId('status')).toHaveTextContent('authenticated'),
    );
    expect(screen.getByTestId('onboarded')).toHaveTextContent('true');
    expect(screen.getByTestId('conflict')).toHaveTextContent('none');
  });

  it('ApiError carries the HTTP status for callers', () => {
    const err = new ApiError(409, '{"detail":"x"}');
    expect(err).toBeInstanceOf(Error);
    expect(err.status).toBe(409);
    expect(err.message).toContain('409');
  });
});
