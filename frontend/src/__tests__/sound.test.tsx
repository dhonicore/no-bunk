import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import {
  render,
  screen,
  waitFor,
  fireEvent,
  renderHook,
  act,
} from '@testing-library/react';
import { AuthProvider } from '../lib/auth';
import { Profile } from '../pages/Profile';
import { useSoundEnabled, playConfirm, primeAudio } from '../lib/sound';
import { invalidateCache } from '../lib/useCachedQuery';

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

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.removeItem('nobunk:sound');
  invalidateCache('user-profile');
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

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('sound preference', () => {
  it('is off by default', () => {
    const { result } = renderHook(() => useSoundEnabled());
    expect(result.current[0]).toBe(false);
  });

  it('persists across hook instances once enabled', () => {
    const { result } = renderHook(() => useSoundEnabled());
    act(() => {
      result.current[1](true);
    });
    expect(localStorage.getItem('nobunk:sound')).toBe('on');

    const { result: reread } = renderHook(() => useSoundEnabled());
    expect(reread.current[0]).toBe(true);
  });

  it('playConfirm never throws without WebAudio', () => {
    expect(() => playConfirm()).not.toThrow();
  });

  it('primeAudio never throws without WebAudio', () => {
    expect(() => primeAudio()).not.toThrow();
  });

  it('playConfirm synthesizes a single soft tick when WebAudio exists', () => {
    const osc = {
      type: '',
      frequency: { setValueAtTime: vi.fn() },
      connect: vi.fn(),
      start: vi.fn(),
      stop: vi.fn(),
    };
    const gainNode = {
      gain: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() },
      connect: vi.fn(),
    };
    const ctx = {
      state: 'suspended',
      resume: vi.fn(),
      currentTime: 0,
      createOscillator: vi.fn(() => osc),
      createGain: vi.fn(() => gainNode),
      destination: {},
    };
    // NB: regular function — arrow functions cannot be used with `new`.
    vi.stubGlobal('AudioContext', vi.fn(function () { return ctx; }));

    playConfirm();

    expect(osc.type).toBe('sine');
    expect(osc.frequency.setValueAtTime).toHaveBeenCalledWith(660, 0);
    expect(osc.connect).toHaveBeenCalledTimes(1);
    expect(osc.start).toHaveBeenCalledTimes(1);
    expect(osc.stop).toHaveBeenCalledTimes(1);

    // Priming resumes a suspended context inside the user gesture.
    primeAudio();
    expect(ctx.resume).toHaveBeenCalled();
  });

  it('profile toggle controls the preference', async () => {
    render(
      <AuthProvider>
        <Profile />
      </AuthProvider>,
    );

    const toggle = await waitFor(() =>
      screen.getByRole('switch', { name: 'Sound effects' }),
    );
    expect(toggle).toHaveAttribute('aria-checked', 'false');

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    expect(localStorage.getItem('nobunk:sound')).toBe('on');

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    expect(localStorage.getItem('nobunk:sound')).toBe('off');
  });
});
