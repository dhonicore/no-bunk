import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { AuthProvider } from '../lib/auth';
import { Dashboard } from '../components/dashboard/Dashboard';
import { Timetable } from '../pages/Timetable';
import { Profile } from '../pages/Profile';
import { UpcomingSchedule } from '../components/dashboard/UpcomingSchedule';
import {
  fetchDashboard,
  fetchTodayForecast,
  fetchSemesterForecast,
  fetchUpcomingForecast,
  fetchWeekTimetable,
  recordAttendance,
  patchUser,
} from '../lib/api';
import { invalidateCache } from '../lib/useCachedQuery';

vi.mock('../lib/api', () => ({
  fetchDashboard: vi.fn(),
  fetchTodayForecast: vi.fn(),
  fetchSemesterForecast: vi.fn(),
  fetchUpcomingForecast: vi.fn(),
  fetchWeekTimetable: vi.fn(),
  recordAttendance: vi.fn(),
  patchUser: vi.fn(),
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

const DASH_FIXTURE = {
  overallPercentage: 80,
  totalConducted: 20,
  totalPresent: 16,
  totalBunksLeft: 0,
  dangerCount: 0,
  totalSubjects: 1,
  target: 85,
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

const TODAY_FIXTURE = {
  date: '2026-09-21',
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
      after_skip_percentage: 76.2,
      can_bunk_today: false,
      reason: 'You need to attend this class',
    },
  ],
};

function mockDashboardApi() {
  vi.mocked(fetchDashboard).mockResolvedValue(DASH_FIXTURE as never);
  vi.mocked(fetchTodayForecast).mockResolvedValue(TODAY_FIXTURE as never);
  vi.mocked(fetchSemesterForecast).mockResolvedValue({ subjects: [] } as never);
  vi.mocked(fetchUpcomingForecast).mockResolvedValue({ days: [] } as never);
  vi.mocked(recordAttendance).mockResolvedValue(undefined);
  vi.mocked(patchUser).mockResolvedValue(undefined);
}

function renderWithAuth(ui: React.ReactElement) {
  return render(<AuthProvider>{ui}</AuthProvider>);
}

beforeEach(() => {
  vi.clearAllMocks();
  mockFetchMe();
  for (const key of [
    'dashboard',
    'today-forecast',
    'semester-forecast',
    'upcoming-forecast',
    'week-timetable',
    'user-profile',
  ]) {
    invalidateCache(key);
  }
  mockDashboardApi();
});

describe('interaction feedback', () => {
  it('timetable shows a layout-preserving skeleton while loading', () => {
    vi.mocked(fetchWeekTimetable).mockImplementation(() => new Promise(() => {}));
    render(<Timetable />);

    expect(screen.getByTestId('timetable-skeleton')).toBeInTheDocument();
    // Title stays mounted so the header does not shift when data arrives.
    expect(screen.getByText('Timetable')).toBeInTheDocument();
  });

  it('upcoming schedule shows a skeleton while loading', () => {
    render(<UpcomingSchedule days={null} />);

    expect(screen.getByTestId('upcoming-skeleton')).toBeInTheDocument();
    expect(screen.getByText('Upcoming')).toBeInTheDocument();
  });

  it('dashboard target buttons expose their selected state', async () => {
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: '85%' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.getByRole('button', { name: '75%' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );
  });

  it('dashboard surfaces a visible error when recording fails', async () => {
    vi.mocked(recordAttendance).mockRejectedValueOnce(new Error('network down'));
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Absent' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        "Couldn't save attendance. Try again.",
      ),
    );
  });

  it('profile highlights the new target immediately, before the save resolves', async () => {
    let resolvePatch!: (v: void) => void;
    vi.mocked(patchUser).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePatch = resolve; }),
    );
    renderWithAuth(<Profile />);

    await waitFor(() =>
      expect(screen.getByRole('button', { name: '85%' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );

    fireEvent.click(screen.getByRole('button', { name: '75%' }));

    // Optimistic: highlighted before the PATCH promise settles.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '75%' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );
    expect(screen.getByRole('button', { name: '85%' })).toHaveAttribute(
      'aria-pressed',
      'false',
    );

    resolvePatch();
    await waitFor(() =>
      expect(vi.mocked(patchUser)).toHaveBeenCalledWith({
        attendance_target: 75,
      }),
    );
  });
});
