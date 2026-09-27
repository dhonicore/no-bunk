import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../lib/auth';
import { Profile } from '../pages/Profile';
import {
  ThemeProvider,
  readStoredTheme,
  resolveTheme,
  applyTheme,
} from '../lib/theme';

vi.mock('../lib/api', () => ({
  patchUser: vi.fn(),
  fetchDashboard: vi.fn().mockResolvedValue({
    overall_percentage: 0,
    total_conducted: 0,
    total_present: 0,
    total_bunks_left: 0,
    danger_count: 0,
    total_subjects: 0,
    target: 85,
    target_floor: 85,
    target_goal: 85,
    phase: { name: 'Semester', start_date: '', end_date: '', target_pct: 85 },
    subjects: [],
  }),
  fetchTodayForecast: vi.fn().mockResolvedValue({
    date: '', section: '', batch: null, is_holiday: false, is_blackout: false,
    blackout_title: null, effective_day: null, is_override: false,
    target: 85, target_floor: 85, target_goal: 85, classes: [],
  }),
  fetchSemesterForecast: vi.fn().mockResolvedValue({
    target: 85, target_floor: 85, target_goal: 85,
    phase: { name: 'Semester', start_date: '', end_date: '', target_pct: 85 },
    semester: { id: '', start_date: '', end_date: '' },
    as_of: '', subjects: [], overall: {},
  }),
  fetchUpcomingForecast: vi.fn().mockResolvedValue({ days: [] }),
}));

vi.mock('../lib/supabase', () => ({
  supabase: {
    auth: {
      onAuthStateChange: vi.fn((cb: (...args: unknown[]) => void) => {
        Promise.resolve().then(() =>
          cb('INITIAL_SESSION', {
            access_token: 'fake-jwt',
            user: { id: 'user-1', email: 'user@example.com' },
          }),
        );
        return { data: { subscription: { unsubscribe: vi.fn() } } };
      }),
      signOut: vi.fn(async () => ({})),
      getSession: vi.fn(async () => ({
        data: {
          session: {
            access_token: 'fake-jwt',
            user: { id: 'user-1', email: 'user@example.com' },
          },
        },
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

function stubMatchMedia(matches: boolean) {
  const listeners = new Set<() => void>();
  const mq = {
    matches,
    addEventListener: vi.fn((_type: string, cb: () => void) => {
      listeners.add(cb);
    }),
    removeEventListener: vi.fn((cb: () => void) => {
      listeners.delete(cb);
    }),
    dispatch() {
      listeners.forEach((cb) => cb());
    },
  };
  (window as unknown as Record<string, unknown>).matchMedia = vi.fn(() => mq);
  return mq;
}

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.clear();
  document.documentElement.removeAttribute('data-theme');
  document.querySelector('meta[name="theme-color"]')?.remove();
  globalThis.fetch = vi.fn(async (url: string | URL | Request) => {
    const urlStr = typeof url === 'string' ? url : url.toString();
    if (urlStr.includes('/api/users/me')) {
      return new Response(JSON.stringify(USER_ME_BODY), {
        status: 200,
        headers: { 'Content-Type': 'application/json' },
      });
    }
    return new Response(JSON.stringify({}), {
      status: 200,
      headers: { 'Content-Type': 'application/json' },
    });
  }) as unknown as typeof fetch;
});

const NATIVE_MATCH_MEDIA =
  typeof window !== 'undefined' && 'matchMedia' in window;

afterEach(() => {
  if (!NATIVE_MATCH_MEDIA) {
    delete (window as unknown as Record<string, unknown>).matchMedia;
  }
  document.documentElement.removeAttribute('data-theme');
});

describe('theme preference', () => {
  it('defaults to dark with no stored preference', () => {
    expect(readStoredTheme()).toBe('dark');
  });

  it('round-trips the stored preference', () => {
    localStorage.setItem('nobunk:theme', 'light');
    expect(readStoredTheme()).toBe('light');
    localStorage.setItem('nobunk:theme', 'system');
    expect(readStoredTheme()).toBe('system');
    localStorage.setItem('nobunk:theme', 'neon');
    expect(readStoredTheme()).toBe('dark');
  });

  it('resolveTheme follows explicit choices and the OS in system mode', () => {
    expect(resolveTheme('light')).toBe('light');
    expect(resolveTheme('dark')).toBe('dark');
    stubMatchMedia(true);
    expect(resolveTheme('system')).toBe('light');
    stubMatchMedia(false);
    expect(resolveTheme('system')).toBe('dark');
  });

  it('applyTheme sets the document theme and theme-color meta', () => {
    const meta = document.createElement('meta');
    meta.setAttribute('name', 'theme-color');
    document.head.appendChild(meta);

    applyTheme('light');
    expect(document.documentElement.dataset.theme).toBe('light');
    expect(meta.getAttribute('content')).toBe('#F4F2ED');

    applyTheme('dark');
    expect(document.documentElement.dataset.theme).toBe('dark');
    expect(meta.getAttribute('content')).toBe('#0E0E10');
  });

  it('system mode follows OS changes live', () => {
    const mq = stubMatchMedia(false);
    localStorage.setItem('nobunk:theme', 'system');
    render(
      <ThemeProvider>
        <div>probe</div>
      </ThemeProvider>,
    );
    expect(document.documentElement.dataset.theme).toBe('dark');

    mq.matches = true;
    mq.dispatch();
    expect(document.documentElement.dataset.theme).toBe('light');
  });
});

describe('appearance section', () => {
  function renderProfile() {
    return render(
      <MemoryRouter>
        <ThemeProvider>
          <AuthProvider>
            <Profile />
          </AuthProvider>
        </ThemeProvider>
      </MemoryRouter>,
    );
  }

  it('offers System, Light, and Dark with the current choice pressed', async () => {
    renderProfile();

    await waitFor(() => expect(screen.getByText('Appearance')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'system' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
    expect(screen.getByRole('button', { name: 'dark' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('persists the selection and applies it to the document', async () => {
    renderProfile();

    await waitFor(() => expect(screen.getByText('Appearance')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'light' }));

    await waitFor(() =>
      expect(document.documentElement.dataset.theme).toBe('light'),
    );
    expect(localStorage.getItem('nobunk:theme')).toBe('light');
    expect(screen.getByRole('button', { name: 'light' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
  });

  it('switching themes fires no API requests', async () => {
    renderProfile();

    await waitFor(() => expect(screen.getByText('Appearance')).toBeInTheDocument());
    const callsBefore = (globalThis.fetch as unknown as { mock: { calls: unknown[] } })
      .mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'light' }));

    await waitFor(() =>
      expect(document.documentElement.dataset.theme).toBe('light'),
    );
    expect(
      (globalThis.fetch as unknown as { mock: { calls: unknown[] } }).mock.calls.length,
    ).toBe(callsBefore);
  });
});
