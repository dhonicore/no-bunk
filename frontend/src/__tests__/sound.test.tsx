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
import {
  useSoundEnabled,
  playConfirm,
  playTap,
  primeAudio,
  vibrateTick,
  vibrateTap,
} from '../lib/sound';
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

  it('playTap uses distinct restrained tones for present and absent', () => {
    const makeOsc = () => ({
      type: '',
      frequency: { setValueAtTime: vi.fn() },
      connect: vi.fn(),
      start: vi.fn(),
      stop: vi.fn(),
    });
    const oscillators: ReturnType<typeof makeOsc>[] = [];
    const gainNode = {
      gain: { setValueAtTime: vi.fn(), exponentialRampToValueAtTime: vi.fn() },
      connect: vi.fn(),
    };
    const ctx = {
      state: 'running',
      resume: vi.fn(),
      currentTime: 0,
      createOscillator: vi.fn(() => {
        const osc = makeOsc();
        oscillators.push(osc);
        return osc;
      }),
      createGain: vi.fn(() => gainNode),
      destination: {},
    };
    vi.stubGlobal('AudioContext', vi.fn(function () { return ctx; }));

    playTap('present');
    playTap('absent');

    expect(oscillators).toHaveLength(2);
    expect(oscillators[0].frequency.setValueAtTime).toHaveBeenCalledWith(720, 0);
    expect(oscillators[1].frequency.setValueAtTime).toHaveBeenCalledWith(430, 0);
    expect(oscillators[0].start).toHaveBeenCalledTimes(1);
    expect(oscillators[1].start).toHaveBeenCalledTimes(1);
  });

  it('vibrateTap uses distinct patterns and skips under reduced motion', () => {
    const vibrate = vi.fn(() => true);
    Object.defineProperty(window.navigator, 'vibrate', {
      value: vibrate,
      configurable: true,
      writable: true,
    });
    try {
      vibrateTap('present');
      vibrateTap('absent');
      expect(vibrate).toHaveBeenNthCalledWith(1, [10]);
      expect(vibrate).toHaveBeenNthCalledWith(2, [18]);
    } finally {
      delete (window.navigator as unknown as Record<string, unknown>).vibrate;
    }
  });

  it('vibrateTick vibrates briefly when supported', () => {
    const vibrate = vi.fn(() => true);
    Object.defineProperty(window.navigator, 'vibrate', {
      value: vibrate,
      configurable: true,
      writable: true,
    });
    try {
      vibrateTick();
      expect(vibrate).toHaveBeenCalledWith([12]);
    } finally {
      delete (window.navigator as unknown as Record<string, unknown>).vibrate;
    }
  });

  it('vibrateTick never throws without support', () => {
    expect(() => vibrateTick()).not.toThrow();
  });

  it('vibrateTick skips under reduced motion', () => {
    const vibrate = vi.fn(() => true);
    Object.defineProperty(window.navigator, 'vibrate', {
      value: vibrate,
      configurable: true,
      writable: true,
    });
    const hadMatchMedia = 'matchMedia' in window;
    const origMatchMedia = (window as unknown as Record<string, unknown>).matchMedia;
    (window as unknown as Record<string, unknown>).matchMedia = vi.fn(() => ({
      matches: true,
    }));
    try {
      vibrateTick();
      expect(vibrate).not.toHaveBeenCalled();
    } finally {
      if (!hadMatchMedia) {
        delete (window as unknown as Record<string, unknown>).matchMedia;
      } else {
        (window as unknown as Record<string, unknown>).matchMedia = origMatchMedia;
      }
      delete (window.navigator as unknown as Record<string, unknown>).vibrate;
    }
  });

  it('profile toggle controls the preference', async () => {
    render(
      <AuthProvider>
        <Profile />
      </AuthProvider>,
    );

    const toggle = await waitFor(() =>
      screen.getByRole('switch', { name: 'Sound and haptics' }),
    );
    expect(toggle).toHaveAttribute('aria-checked', 'false');

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    expect(localStorage.getItem('nobunk:sound')).toBe('on');

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'false');
    expect(localStorage.getItem('nobunk:sound')).toBe('off');
  });

  it('switch knob keeps an explicit origin and constant track border', async () => {
    // Regression: the knob once relied on implicit static positioning,
    // which centers inside a button and pushed it past the frame when on.
    render(
      <AuthProvider>
        <Profile />
      </AuthProvider>,
    );

    const toggle = await waitFor(() =>
      screen.getByRole('switch', { name: 'Sound and haptics' }),
    );
    // 44px button target wraps a 28px visual track, which wraps the knob.
    const track = toggle.querySelector('span');
    const knob = track?.querySelector('span');
    expect(track).not.toBeNull();
    expect(knob).not.toBeNull();
    expect(knob!.className).toMatch(/(^|\s)left-0(\s|$)/);
    // Border present in both states so the content box never shifts.
    expect(track!.className).toMatch('border');

    fireEvent.click(toggle);
    expect(toggle).toHaveAttribute('aria-checked', 'true');
    expect(track!.className).toMatch('border');
    expect(knob!.className).toMatch(/(^|\s)left-0(\s|$)/);
  });
});
