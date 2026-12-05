import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter, Routes, Route } from 'react-router-dom';
import { AuthProvider } from '../lib/auth';
import { History } from '../pages/History';
import { Dashboard } from '../components/dashboard/Dashboard';
import { BottomNav } from '../components/dashboard/BottomNav';
import {
  fetchHome,
  fetchTodayForecast,
  fetchSemesterForecast,
  fetchBaselines,
  recordAttendance,
  deleteAttendance,
  patchUser,
  ApiError,
} from '../lib/api';
import { invalidateCache } from '../lib/useCachedQuery';
import { useSoundEnabled, playTap, primeAudio, vibrateTap } from '../lib/sound';

vi.mock('../lib/sound', () => ({
  useSoundEnabled: vi.fn(() => [false, vi.fn()]),
  playTap: vi.fn(),
  primeAudio: vi.fn(),
  vibrateTap: vi.fn(),
}));

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual<typeof import('../lib/api')>('../lib/api');
  return {
    ...actual,
    fetchHome: vi.fn(),
    mapDashboardResponse: vi.fn((raw) => raw),
    fetchTodayForecast: vi.fn(),
    fetchSemesterForecast: vi.fn(),
    fetchBaselines: vi.fn(),
    fetchUpcomingForecast: vi.fn(),
    recordAttendance: vi.fn(),
    deleteAttendance: vi.fn(),
    patchUser: vi.fn(),
  };
});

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

function mockFetchMe() {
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
}

const SEM_BOUNDS = {
  semester: { id: 'sem1', start_date: '2026-09-08', end_date: '2026-12-31' },
  subjects: [],
};

const DASH_FIXTURE = {
  overallPercentage: 80,
  totalConducted: 20,
  totalPresent: 16,
  totalBunksLeft: 0,
  dangerCount: 0,
  totalSubjects: 1,
  target: 85,
  statusTarget: 85,
  planningTarget: 85,
  subjects: [
    {
      id: 'ddco',
      name: 'DDCO',
      code: '',
      attended: 16,
      total: 20,
      percentage: 80,
      target: 85,
      safeBunks: 0,
      status: 'safe',
    },
  ],
  userName: '',
  section: 'A',
  batch: 'A2',
};

function dayFixture(date: string, over: Record<string, unknown> = {}) {
  return {
    date,
    section: 'A',
    batch: 'A2',
    is_holiday: false,
    is_blackout: false,
    blackout_title: null,
    effective_day: null,
    is_override: false,
    target: 85,
    classes: [
      {
        subject_id: 'ddco',
        subject_name: 'DDCO',
        is_lab: false,
        start_time: '08:00',
        end_time: '09:00',
        room: 'Room 301',
        batch: null,
        recorded_status: null,
        current_percentage: 80,
        after_skip_percentage: 76,
        can_bunk_today: false,
        reason: 'x',
      },
      {
        subject_id: 'dsalab',
        subject_name: 'DSA Lab',
        is_lab: true,
        start_time: '10:00',
        end_time: '12:00',
        room: 'Lab 2',
        batch: 'A2',
        recorded_status: 'present',
        current_percentage: 100,
        after_skip_percentage: 90,
        can_bunk_today: true,
        reason: 'y',
      },
    ],
    ...over,
  };
}

function localISO(d: Date): string {
  const m = String(d.getMonth() + 1).padStart(2, '0');
  const day = String(d.getDate()).padStart(2, '0');
  return `${d.getFullYear()}-${m}-${day}`;
}

function renderHistory(path = '/history') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <AuthProvider>
        <History />
      </AuthProvider>
    </MemoryRouter>,
  );
}

/**
 * Date-echoing day mock: the response stamp always matches the requested
 * date, so the detail view never depends on the system clock. Sessions
 * stay constant; only the stamp follows the request.
 */
function mockDayEcho(classes?: Record<string, unknown>[]) {
  vi.mocked(fetchTodayForecast).mockImplementation(async (date?: string) => {
    const iso = date ?? '2026-09-20';
    const base = dayFixture(iso);
    if (classes) base.classes = classes as never;
    return base as never;
  });
}

function clearHistoryCache() {
  // history-day:* keys persist in the module cache across tests; the
  // real yesterday can also collide with system-clock-adjacent fixtures.
  // Every explicit ?date= used below must be listed here.
  const dates = new Set<string>([
    '2026-09-20',
    '2026-09-19',
    '2026-09-18',
    '2026-09-14',
    '2026-09-13',
  ]);
  const now = new Date();
  dates.add(localISO(now));
  const yesterday = new Date(now);
  yesterday.setDate(yesterday.getDate() - 1);
  dates.add(localISO(yesterday));
  for (const d of dates) invalidateCache(`history-day:${d}`);
}

beforeEach(() => {
  // Fixed-date fixtures assume this "today"; only Date is faked so waitFor
  // and the real retry timers keep working.
  vi.useFakeTimers({ toFake: ['Date'] });
  vi.setSystemTime(new Date('2026-09-20T12:00:00'));
  vi.clearAllMocks();
  vi.mocked(useSoundEnabled).mockReturnValue([false, vi.fn()]);
  mockFetchMe();
  localStorage.clear();
  for (const key of [
    'home',
    'dashboard',
    'today-forecast',
    'semester-forecast',
    'upcoming-forecast',
    'week-timetable',
    'user-profile',
    'attendance-baseline',
  ]) {
    invalidateCache(key);
  }
  clearHistoryCache();
  vi.mocked(fetchSemesterForecast).mockResolvedValue(SEM_BOUNDS as never);
  vi.mocked(fetchBaselines).mockResolvedValue({ baselines: [] } as never);
  vi.mocked(fetchHome).mockResolvedValue({
    dashboard: DASH_FIXTURE,
    today: dayFixture('2026-09-20'),
    semester: SEM_BOUNDS,
    upcoming: { days: [] },
    pending_yesterday: true,
    yesterday_unmarked_count: 1,
    yesterday_date: '2026-09-19',
  } as never);
  vi.mocked(patchUser).mockResolvedValue(undefined);
  vi.mocked(recordAttendance).mockResolvedValue(undefined);
  vi.mocked(deleteAttendance).mockResolvedValue({ message: 'record deleted', deleted: true });
});

afterEach(() => {
  vi.useRealTimers();
});

describe('attendance history', () => {
  it('shows sessions with Present, Absent, and Unmarked states', async () => {
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.getByText('DSA Lab')).toBeInTheDocument();
    // Recorded session shows pressed state; unmarked shows neutral buttons.
    expect(screen.getByRole('button', { name: 'Present DSA Lab' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByText('Unmarked')).toBeInTheDocument();
    expect(screen.getByText(/8 AM–9 AM · Room 301/)).toBeInTheDocument();
    expect(screen.getByText(/10 AM–12 PM · Lab 2/)).toBeInTheDocument();
  });

  it('defaults to yesterday without a date param', async () => {
    vi.mocked(fetchTodayForecast).mockImplementation(async (date?: string) =>
      date ? (dayFixture(date) as never) : (dayFixture('2026-09-20') as never),
    );
    const now = new Date();
    now.setDate(now.getDate() - 1);
    const expected = localISO(now);
    renderHistory('/history');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    const calls = vi.mocked(fetchTodayForecast).mock.calls;
    expect(calls.length).toBeGreaterThan(0);
    expect(calls[0][0]).toBe(expected);
  });

  it('coerces invalid and future dates to yesterday', async () => {
    mockDayEcho();
    const { unmount } = renderHistory('/history?date=not-a-date');
    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    let arg = vi.mocked(fetchTodayForecast).mock.calls[0][0] as string;
    expect(/^\d{4}-\d{2}-\d{2}$/.test(arg)).toBe(true);
    const now = new Date();
    expect(arg <= localISO(now)).toBe(true);
    unmount();

    vi.clearAllMocks();
    mockFetchMe();
    clearHistoryCache();
    renderHistory('/history?date=2999-01-01');
    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    arg = vi.mocked(fetchTodayForecast).mock.calls[0][0] as string;
    expect(arg <= localISO(new Date())).toBe(true);
  });

  it('marks a forgotten session and confirms on success', async () => {
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));

    await waitFor(() =>
      expect(vi.mocked(recordAttendance)).toHaveBeenCalledWith(
        'ddco',
        '2026-09-20',
        'present',
      ),
    );
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Present DDCO' }),
      ).toHaveAttribute('aria-pressed', 'true'),
    );
    // Detail refetched so the UI converges on authoritative state.
    await waitFor(() =>
      expect(vi.mocked(fetchTodayForecast).mock.calls.length).toBeGreaterThan(1),
    );
  });

  it('acknowledges Present immediately, before the save resolves', async () => {
    vi.mocked(useSoundEnabled).mockReturnValue([true, vi.fn()]);
    let resolvePost!: () => void;
    vi.mocked(recordAttendance).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePost = resolve; }),
    );
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));

    expect(vi.mocked(primeAudio)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(playTap)).toHaveBeenCalledWith('present');
    expect(vi.mocked(vibrateTap)).toHaveBeenCalledWith('present');
    expect(screen.getByText('Saving…')).toBeInTheDocument();

    resolvePost();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Present DDCO' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );
    expect(vi.mocked(playTap)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(vibrateTap)).toHaveBeenCalledTimes(1);
  });

  it('undo acknowledges the tap with the neutral tone', async () => {
    vi.mocked(useSoundEnabled).mockReturnValue([true, vi.fn()]);
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DSA Lab')).toBeInTheDocument());
    // DSA Lab is already present; tapping Present undoes it.
    fireEvent.click(screen.getByRole('button', { name: 'Present DSA Lab' }));

    expect(vi.mocked(playTap)).toHaveBeenCalledWith('neutral');
    expect(vi.mocked(vibrateTap)).toHaveBeenCalledWith('neutral');
  });

  it('ignores a same-tick double tap before the disabled state renders', async () => {
    let resolvePost!: () => void;
    vi.mocked(recordAttendance).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePost = resolve; }),
    );
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    const present = screen.getByRole('button', { name: 'Present DDCO' });
    fireEvent.click(present);
    fireEvent.click(present);

    expect(vi.mocked(recordAttendance)).toHaveBeenCalledTimes(1);
    resolvePost();
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Present DDCO' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );
  });

  it('ignores a failed response for a date the user already left', async () => {
    let rejectPost!: (err: Error) => void;
    vi.mocked(recordAttendance).mockImplementation(
      () => new Promise<void>((_resolve, reject) => { rejectPost = reject; }),
    );
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));
    await waitFor(() => expect(screen.getByText('Saving…')).toBeInTheDocument());

    fireEvent.click(screen.getByRole('button', { name: /Saturday, Sep 19/ }));
    await waitFor(() => expect(screen.getByText('Saturday, Sep 19')).toBeInTheDocument());

    rejectPost(new Error('offline'));
    await waitFor(() =>
      expect(screen.queryByRole('alert')).not.toBeInTheDocument(),
    );
    expect(screen.getByText('Unmarked')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Present DDCO' }),
    ).toHaveAttribute('aria-pressed', 'false');
  });

  it('placeholder to keep structure', async () => {
    expect(true).toBe(true);
  });

  it('corrects a previously recorded session', async () => {
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DSA Lab')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Absent DSA Lab' }));

    await waitFor(() =>
      expect(vi.mocked(recordAttendance)).toHaveBeenCalledWith(
        'dsalab',
        '2026-09-20',
        'absent',
      ),
    );
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Absent DSA Lab' }),
      ).toHaveAttribute('aria-pressed', 'true'),
    );
  });

  it('shows saving state while the request is in flight', async () => {
    let resolvePost!: () => void;
    vi.mocked(recordAttendance).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePost = resolve; }),
    );
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));

    expect(await screen.findByRole('status')).toHaveTextContent('Saving…');
    const tapped = screen.getByRole('button', { name: 'Present DDCO' });
    expect(tapped).toBeDisabled();
    resolvePost();
    await waitFor(() =>
      expect(tapped).toHaveAttribute('aria-pressed', 'true'),
    );
  });

  it('disables per-class edits for a day covered by the onboarding baseline', async () => {
    mockDayEcho();
    vi.mocked(fetchBaselines).mockResolvedValue({
      baselines: [
        { subject_id: 'ddco', as_of_date: '2026-09-20' },
        { subject_id: 'dsalab', as_of_date: '2026-09-20' },
      ],
    } as never);
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.getAllByText('In baseline')).toHaveLength(2);
    const present = screen.getByRole('button', { name: 'Present DDCO' });
    expect(present).toBeDisabled();
    fireEvent.click(present);
    expect(vi.mocked(recordAttendance)).not.toHaveBeenCalled();
    expect(
      screen.getAllByText(/Included in your onboarding baseline/).length,
    ).toBeGreaterThan(0);
  });

  it('allows marking a day after the baseline cutoff', async () => {
    mockDayEcho();
    vi.mocked(fetchBaselines).mockResolvedValue({
      baselines: [
        { subject_id: 'ddco', as_of_date: '2026-09-19' },
        { subject_id: 'dsalab', as_of_date: '2026-09-19' },
      ],
    } as never);
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    const present = screen.getByRole('button', { name: 'Present DDCO' });
    expect(present).not.toBeDisabled();
    fireEvent.click(present);
    await waitFor(() =>
      expect(vi.mocked(recordAttendance)).toHaveBeenCalledWith(
        'ddco',
        '2026-09-20',
        'present',
      ),
    );
  });

  it('uses the backend editable_from for a legacy baseline boundary', async () => {
    mockDayEcho();
    vi.mocked(fetchBaselines).mockResolvedValue({
      baselines: [{
        subject_id: 'ddco',
        as_of_date: null,
        edit_mode: 'before_created',
        edit_cutoff: '2026-09-20',
        editable_from: '2026-09-20',
      }],
    } as never);
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    const present = screen.getByRole('button', { name: 'Present DDCO' });
    expect(present).not.toBeDisabled();
    fireEvent.click(present);
    await waitFor(() =>
      expect(vi.mocked(recordAttendance)).toHaveBeenCalledWith(
        'ddco',
        '2026-09-20',
        'present',
      ),
    );
  });

  it('disables a legacy baseline day before editable_from', async () => {
    mockDayEcho();
    vi.mocked(fetchBaselines).mockResolvedValue({
      baselines: [{
        subject_id: 'ddco',
        as_of_date: null,
        edit_mode: 'before_created',
        edit_cutoff: '2026-09-20',
        editable_from: '2026-09-20',
      }],
    } as never);
    renderHistory('/history?date=2026-09-19');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.getByText('In baseline')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Present DDCO' })).toBeDisabled();
    expect(vi.mocked(recordAttendance)).not.toHaveBeenCalled();
  });

  it('shows a blocked legacy baseline as unavailable', async () => {
    mockDayEcho();
    vi.mocked(fetchBaselines).mockResolvedValue({
      baselines: [{
        subject_id: 'ddco',
        as_of_date: null,
        edit_mode: 'blocked',
        edit_cutoff: null,
        editable_from: null,
      }],
    } as never);
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.getByText('Baseline incomplete')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Present DDCO' })).toBeDisabled();
    expect(vi.mocked(recordAttendance)).not.toHaveBeenCalled();
  });

  it('fails closed for a legacy baseline without canonical fields', async () => {
    mockDayEcho();
    vi.mocked(fetchBaselines).mockResolvedValue({
      baselines: [{ subject_id: 'ddco', as_of_date: null }],
    } as never);
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.getByText('Baseline incomplete')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Present DDCO' })).toBeDisabled();
    expect(vi.mocked(recordAttendance)).not.toHaveBeenCalled();
  });

  it('shows an actionable message for an expired session', async () => {
    vi.mocked(recordAttendance).mockRejectedValueOnce(new ApiError(401));
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        'Your session has expired. Please sign in again.',
      ),
    );
    expect(
      screen.getByRole('button', { name: 'Present DDCO' }),
    ).toHaveAttribute('aria-pressed', 'false');
  });

  it('shows an actionable message for a conflicting write', async () => {
    vi.mocked(recordAttendance).mockRejectedValueOnce(new ApiError(409));
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        'This record changed elsewhere. Refresh and try again.',
      ),
    );
  });

  it('shows an actionable message for a server error', async () => {
    vi.mocked(recordAttendance).mockRejectedValueOnce(new ApiError(500));
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        'Something went wrong on our end. Try again.',
      ),
    );
    expect(
      screen.getByRole('button', { name: 'Present DDCO' }),
    ).toHaveAttribute('aria-pressed', 'false');
  });

  it('tracks in-flight saves per subject', async () => {
    const resolvers: Record<string, () => void> = {};
    vi.mocked(recordAttendance).mockImplementation(
      (subjectId: string) =>
        new Promise<void>((resolve) => {
          resolvers[subjectId] = resolve;
        }),
    );
    const base = dayFixture('2026-09-20').classes[0];
    mockDayEcho([
      { ...base, subject_id: 'alpha', subject_name: 'Alpha', recorded_status: null },
      { ...base, subject_id: 'beta', subject_name: 'Beta', recorded_status: null },
    ]);
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('Alpha')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present Alpha' }));
    fireEvent.click(screen.getByRole('button', { name: 'Present Beta' }));

    await waitFor(() => expect(screen.getAllByRole('status')).toHaveLength(2));
    resolvers['alpha']();
    await waitFor(() => expect(screen.getAllByRole('status')).toHaveLength(1));
    resolvers['beta']();
    await waitFor(() =>
      expect(screen.queryByRole('status')).not.toBeInTheDocument(),
    );
  });

  it('failed saves revert without false success', async () => {
    vi.mocked(recordAttendance).mockRejectedValueOnce(new Error('offline'));
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        "Couldn't save attendance. Try again.",
      ),
    );
    expect(
      screen.getByRole('button', { name: 'Present DDCO' }),
    ).toHaveAttribute('aria-pressed', 'false');
    expect(screen.getByText('Unmarked')).toBeInTheDocument();
  });

  it('lab sessions show their time and room', async () => {
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DSA Lab')).toBeInTheDocument());
    expect(screen.getByText(/10 AM–12 PM · Lab 2/)).toBeInTheDocument();
  });

  it('blackout dates show the event title and no markable sessions', async () => {
    vi.mocked(fetchTodayForecast).mockResolvedValue(
      dayFixture('2026-09-18', {
        is_blackout: true,
        blackout_title: 'IAT-1 (BE-I, III, V sem.)',
        classes: [],
      }) as never,
    );
    renderHistory('/history?date=2026-09-18');

    await waitFor(() =>
      expect(screen.getByText('IAT-1 (BE-I, III, V sem.)')).toBeInTheDocument(),
    );
    expect(screen.getByText('No classes to mark.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Present/ })).not.toBeInTheDocument();
  });

  it('off-days with no sessions explain there is nothing to mark', async () => {
    vi.mocked(fetchTodayForecast).mockResolvedValue(
      dayFixture('2026-09-13', { classes: [] }) as never,
    );
    renderHistory('/history?date=2026-09-13');

    await waitFor(() => expect(screen.getByText('No sessions')).toBeInTheDocument());
    expect(
      screen.getByText('Nothing scheduled for your section and batch.'),
    ).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Present/ })).not.toBeInTheDocument();
  });

  it('optimism does not leak when switching dates', async () => {
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Present DDCO' }),
      ).toHaveAttribute('aria-pressed', 'true'),
    );

    // Switch to another day: it must show server state, not date A's tap.
    fireEvent.click(screen.getByRole('button', { name: /Saturday, Sep 19/ }));
    await waitFor(() => expect(screen.getByText('Saturday, Sep 19')).toBeInTheDocument());
    expect(screen.getByText('Unmarked')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: 'Present DDCO' }),
    ).toHaveAttribute('aria-pressed', 'false');
  });

  it('holiday dates show no markable sessions', async () => {
    vi.mocked(fetchTodayForecast).mockResolvedValue(
      dayFixture('2026-09-14', { is_holiday: true, classes: [] }) as never,
    );
    renderHistory('/history?date=2026-09-14');

    await waitFor(() => expect(screen.getByText('Holiday')).toBeInTheDocument());
    expect(screen.getByText('No classes to mark.')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Present/ })).not.toBeInTheDocument();
  });

  it('states the timetable limitation honestly', async () => {
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(
      screen.getByText('Sessions follow the current timetable.'),
    ).toBeInTheDocument();
  });

  it('clamps the strip to the semester start', async () => {
    const now = new Date();
    const semStart = localISO(new Date(now.getFullYear(), now.getMonth(), now.getDate() - 5));
    vi.mocked(fetchSemesterForecast).mockResolvedValue({
      semester: { id: 'sem1', start_date: semStart, end_date: '2026-12-31' },
      subjects: [],
    } as never);
    vi.mocked(fetchTodayForecast).mockImplementation(async (date?: string) =>
      date
        ? (dayFixture(date, { classes: [] }) as never)
        : (dayFixture('2026-09-20') as never),
    );
    renderHistory('/history');

    await waitFor(() => expect(screen.getByText('History')).toBeInTheDocument());
    const dayButtons = screen.getAllByRole('button').filter((b) => {
      const label = b.getAttribute('aria-label') ?? '';
      return /^\w+, \w{3} \d{1,2}$/.test(label);
    });
    // semStart (yesterday-5) through yesterday inclusive: 5 days.
    expect(dayButtons).toHaveLength(5);
    const labels = dayButtons.map((b) => b.getAttribute('aria-label') as string);
    const isoOfLabel = (label: string) => {
      const d = new Date(`${label} ${now.getFullYear()}`);
      return localISO(d);
    };
    const min = labels.map(isoOfLabel).sort()[0];
    expect(min >= semStart).toBe(true);
  });
});

// Friday double-Java (08:00 + 11:20, same subject_id): the engine emits
// two sessions but records are keyed (user, subject, date), so History
// shows ONE markable row — marking one session can never silently flip
// another, because there is no second control.
function fridayFixture() {
  return dayFixture('2026-09-18', {
    classes: [
      {
        subject_id: 'java',
        subject_name: 'Java',
        is_lab: false,
        start_time: '08:00',
        end_time: '09:00',
        room: 'Room 301',
        batch: null,
        recorded_status: null,
        current_percentage: 0,
        after_skip_percentage: 0,
        can_bunk_today: false,
        reason: 'x',
      },
      {
        subject_id: 'java',
        subject_name: 'Java',
        is_lab: false,
        start_time: '11:20',
        end_time: '12:20',
        room: 'Room 301',
        batch: null,
        recorded_status: null,
        current_percentage: 0,
        after_skip_percentage: 0,
        can_bunk_today: false,
        reason: 'x',
      },
    ],
  });
}

describe('multi-session days share one record', () => {
  it('groups same-subject sessions into a single markable row', async () => {
    vi.mocked(fetchTodayForecast).mockResolvedValue(fridayFixture() as never);
    renderHistory('/history?date=2026-09-18');

    await waitFor(() => expect(screen.getByText('Java')).toBeInTheDocument());
    // Both session lines visible under one subject…
    expect(screen.getByText(/8 AM–9 AM · Room 301/)).toBeInTheDocument();
    expect(screen.getByText(/11:20 AM–12:20 PM · Room 301/)).toBeInTheDocument();
    // …but exactly one Present/Absent control pair exists.
    expect(
      screen.getAllByRole('button', { name: /Java/ }),
    ).toHaveLength(2);
    expect(screen.getByText('Unmarked')).toBeInTheDocument();
  });

  it('marking the grouped row issues a single record write', async () => {
    vi.mocked(fetchTodayForecast).mockResolvedValue(fridayFixture() as never);
    renderHistory('/history?date=2026-09-18');

    await waitFor(() => expect(screen.getByText('Java')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present Java' }));

    await waitFor(() =>
      expect(vi.mocked(recordAttendance)).toHaveBeenCalledWith(
        'java',
        '2026-09-18',
        'present',
      ),
    );
    expect(vi.mocked(recordAttendance)).toHaveBeenCalledTimes(1);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Present Java' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );
  });

  it('correcting the grouped row overwrites the single shared record', async () => {
    vi.mocked(fetchTodayForecast).mockResolvedValue(fridayFixture() as never);
    renderHistory('/history?date=2026-09-18');

    await waitFor(() => expect(screen.getByText('Java')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present Java' }));
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Present Java' }),
      ).toHaveAttribute('aria-pressed', 'true'),
    );

    fireEvent.click(screen.getByRole('button', { name: 'Absent Java' }));
    await waitFor(() =>
      expect(vi.mocked(recordAttendance)).toHaveBeenCalledWith(
        'java',
        '2026-09-18',
        'absent',
      ),
    );
    expect(vi.mocked(recordAttendance)).toHaveBeenCalledTimes(2);
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Absent Java' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );
  });
});

describe('undo marking (toggle off)', () => {
  function recordedFixture(status: 'present' | 'absent' = 'present') {
    return dayFixture('2026-09-20', {
      classes: [
        {
          subject_id: 'ddco',
          subject_name: 'DDCO',
          is_lab: false,
          start_time: '08:00',
          end_time: '09:00',
          room: 'Room 301',
          batch: null,
          recorded_status: status,
          current_percentage: 100,
          after_skip_percentage: 90,
          can_bunk_today: true,
          reason: 'y',
        },
      ],
    });
  }

  it('clicking active Present undoes the mark via DELETE', async () => {
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    // Seed a confirmed present record through the UI first.
    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Present DDCO' }),
      ).toHaveAttribute('aria-pressed', 'true'),
    );

    // Tapping the active status undoes it: single DELETE, back to Unmarked.
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));
    await waitFor(() =>
      expect(vi.mocked(deleteAttendance)).toHaveBeenCalledWith(
        'ddco',
        '2026-09-20',
      ),
    );
    expect(vi.mocked(deleteAttendance)).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByText('Unmarked')).toBeInTheDocument());
    expect(
      screen.getByRole('button', { name: 'Present DDCO' }),
    ).toHaveAttribute('aria-pressed', 'false');
    expect(
      screen.getByRole('button', { name: 'Absent DDCO' }),
    ).toHaveAttribute('aria-pressed', 'false');
  });

  it('clicking active Absent undoes the mark', async () => {
    vi.mocked(fetchTodayForecast).mockResolvedValue(recordedFixture('absent') as never);
    // Start from a server-confirmed absent record (no local state).
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Absent DDCO' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Absent DDCO' }));

    await waitFor(() =>
      expect(vi.mocked(deleteAttendance)).toHaveBeenCalledWith(
        'ddco',
        '2026-09-20',
      ),
    );
    await waitFor(() => expect(screen.getByText('Unmarked')).toBeInTheDocument());
    expect(vi.mocked(recordAttendance)).not.toHaveBeenCalled();
  });

  it('failed undo restores the confirmed status without false success', async () => {
    vi.mocked(deleteAttendance).mockRejectedValueOnce(new Error('offline'));
    vi.mocked(fetchTodayForecast).mockResolvedValue(recordedFixture('absent') as never);
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: 'Absent DDCO' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    fireEvent.click(screen.getByRole('button', { name: 'Absent DDCO' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent("Couldn't undo. Try again."),
    );
    // Recorded state restored; no unmarked UI shown.
    expect(screen.getByRole('button', { name: 'Absent DDCO' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.queryByText('Unmarked')).not.toBeInTheDocument();
    expect(vi.mocked(recordAttendance)).not.toHaveBeenCalled();
  });

  it('undo on a grouped multi-session row deletes the single shared record', async () => {
    vi.mocked(fetchTodayForecast).mockResolvedValue(fridayFixture() as never);
    renderHistory('/history?date=2026-09-18');

    await waitFor(() => expect(screen.getByText('Java')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present Java' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Present Java' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );

    // Undo issues exactly one DELETE for the shared record; both session
    // lines remain visible under the single Unmarked state.
    fireEvent.click(screen.getByRole('button', { name: 'Present Java' }));
    await waitFor(() =>
      expect(vi.mocked(deleteAttendance)).toHaveBeenCalledWith(
        'java',
        '2026-09-18',
      ),
    );
    expect(vi.mocked(deleteAttendance)).toHaveBeenCalledTimes(1);
    await waitFor(() => expect(screen.getByText('Unmarked')).toBeInTheDocument());
    expect(screen.getByText(/8 AM–9 AM · Room 301/)).toBeInTheDocument();
    expect(screen.getByText(/11:20 AM–12:20 PM · Room 301/)).toBeInTheDocument();
  });

  it('unmarked rows never issue DELETE (mark path unchanged)', async () => {
    mockDayEcho();
    renderHistory('/history?date=2026-09-20');

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Absent DDCO' }));

    await waitFor(() =>
      expect(vi.mocked(recordAttendance)).toHaveBeenCalledWith(
        'ddco',
        '2026-09-20',
        'absent',
      ),
    );
    expect(vi.mocked(deleteAttendance)).not.toHaveBeenCalled();
  });
});

describe('complete yesterday deep link', () => {
  function renderDashboardRoutes() {
    return render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <AuthProvider>
          <Routes>
            <Route path="/dashboard" element={<Dashboard />} />
            <Route path="/history" element={<History />} />
          </Routes>
        </AuthProvider>
      </MemoryRouter>,
    );
  }

  function yesterdayPretty(): { iso: string; pretty: string } {
    const now = new Date();
    now.setDate(now.getDate() - 1);
    const iso = localISO(now);
    const [y, m, d] = iso.split('-').map(Number);
    const pretty = new Date(y, m - 1, d).toLocaleDateString('en-US', {
      weekday: 'long',
      month: 'short',
      day: 'numeric',
    });
    return { iso, pretty };
  }

  it('opens History at yesterday when the nudge is tapped', async () => {
    mockDayEcho();
    renderDashboardRoutes();

    await waitFor(() => expect(screen.getByText('Complete yesterday')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: /Complete yesterday/ }));

    const { pretty } = yesterdayPretty();
    await waitFor(() => expect(screen.getByText('History')).toBeInTheDocument());
    expect(screen.getByText(pretty)).toBeInTheDocument();
    expect(screen.getByText('DDCO')).toBeInTheDocument();
  });

  it('history saves invalidate dashboard totals so they refresh', async () => {
    mockDayEcho();
    const dash1 = render(
      <MemoryRouter>
        <AuthProvider>
          <Dashboard />
        </AuthProvider>
      </MemoryRouter>,
    );
    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(vi.mocked(fetchHome)).toHaveBeenCalledTimes(1);
    dash1.unmount();

    renderHistory('/history?date=2026-09-20');
    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present DDCO' }));
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Present DDCO' }),
      ).toHaveAttribute('aria-pressed', 'true'),
    );

    // Mount 2: the dashboard cache was invalidated by the save, forcing a
    // refetch that picks up the new totals.
    render(
      <MemoryRouter>
        <AuthProvider>
          <Dashboard />
        </AuthProvider>
      </MemoryRouter>,
    );
    await waitFor(() => expect(vi.mocked(fetchHome)).toHaveBeenCalledTimes(2));
  });
});

describe('bottom navigation', () => {
  it('has Home, Timetable, History, and Profile tabs', () => {
    render(
      <MemoryRouter initialEntries={['/dashboard']}>
        <BottomNav />
      </MemoryRouter>,
    );
    const nav = screen.getByRole('navigation');
    expect(nav).toBeInTheDocument();
    for (const [label, href] of [
      ['Home', '/dashboard'],
      ['Timetable', '/timetable'],
      ['History', '/history'],
      ['Profile', '/profile'],
    ] as const) {
      const link = screen.getByRole('link', { name: new RegExp(label) });
      expect(link).toHaveAttribute('href', href);
    }
    expect(nav.querySelectorAll('a')).toHaveLength(4);
  });
});
