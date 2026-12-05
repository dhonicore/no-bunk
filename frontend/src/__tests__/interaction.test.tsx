import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, render, screen, waitFor, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { AuthProvider } from '../lib/auth';
import { Dashboard } from '../components/dashboard/Dashboard';
import { Timetable } from '../pages/Timetable';
import {
  fetchHome,
  fetchTodayForecast,
  fetchWeekTimetable,
  recordAttendance,
  deleteAttendance,
  patchUser,
  ApiError,
} from '../lib/api';
import { useSoundEnabled, playTap, primeAudio, vibrateTap } from '../lib/sound';
import { invalidateCache } from '../lib/useCachedQuery';

// NB: vi.clearAllMocks() does not reset mockReturnValue overrides, so the
// sound default is re-established explicitly in beforeEach below.

vi.mock('../lib/api', async () => {
  const actual = await vi.importActual<typeof import('../lib/api')>('../lib/api');
  return {
    ...actual,
    fetchHome: vi.fn(),
    mapDashboardResponse: vi.fn((raw) => raw),
    fetchTodayForecast: vi.fn(),
    fetchSemesterForecast: vi.fn(),
    fetchUpcomingForecast: vi.fn(),
    fetchWeekTimetable: vi.fn(),
    recordAttendance: vi.fn(),
    deleteAttendance: vi.fn(),
    patchUser: vi.fn(),
  };
});

vi.mock('../lib/sound', () => ({
  useSoundEnabled: vi.fn(() => [false, vi.fn()]),
  playTap: vi.fn(),
  primeAudio: vi.fn(),
  vibrateTap: vi.fn(),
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
  overallPercentage: 90,
  totalConducted: 20,
  totalPresent: 18,
  totalBunksLeft: 2,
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
      attended: 18,
      total: 20,
      percentage: 90,
      target: 85,
      safeBunks: 2,
      status: 'safe',
      belowTarget: false,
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

const SEMESTER_FIXTURE = {
  subjects: [
    {
      subject_id: 's1',
      name: 'Algebra',
      is_lab: false,
      present: 8,
      conducted: 12,
      current_percentage: 66.7,
      status: 'danger',
      has_data: true,
      remaining_classes: 30,
      max_future_absences: 0,
      required_remaining_attendance: 25,
      attainable: true,
      best_final_percentage: 90,
      worst_final_percentage: 19,
      final_percentage_if_using_budget: 75,
      can_bunk_today: false,
      after_skip_percentage: 61.5,
      next_class: null,
    },
  ],
};

function mockDashboardApi(overrides: Record<string, unknown> = {}) {
  vi.mocked(fetchHome).mockResolvedValue({
    dashboard: DASH_FIXTURE,
    today: TODAY_FIXTURE,
    semester: SEMESTER_FIXTURE,
    upcoming: { days: [] },
    pending_yesterday: false,
    yesterday_unmarked_count: 0,
    yesterday_date: '2026-09-20',
    ...overrides,
  } as never);
  // History screen still uses the granular endpoints.
  vi.mocked(fetchTodayForecast).mockResolvedValue(TODAY_FIXTURE as never);
  vi.mocked(recordAttendance).mockResolvedValue(undefined);
  vi.mocked(deleteAttendance).mockResolvedValue({ message: 'record deleted', deleted: true });
  vi.mocked(patchUser).mockResolvedValue(undefined);
}

/** Home payload that flips today to recorded-present after the first fetch. */
function mockTodayFlipToPresent() {
  let homeCalls = 0;
  vi.mocked(fetchHome).mockImplementation(async () => {
    homeCalls += 1;
    const recorded = homeCalls > 1;
    return {
      dashboard: DASH_FIXTURE,
      today: recorded
        ? {
            ...TODAY_FIXTURE,
            classes: [{ ...TODAY_FIXTURE.classes[0], recorded_status: 'present' }],
          }
        : TODAY_FIXTURE,
      semester: SEMESTER_FIXTURE,
      upcoming: { days: [] },
      pending_yesterday: false,
      yesterday_unmarked_count: 0,
      yesterday_date: '2026-09-20',
    } as never;
  });
}

function renderWithAuth(ui: React.ReactElement) {
  // MemoryRouter: Dashboard navigates to History via useNavigate.
  return render(
    <MemoryRouter>
      <AuthProvider>{ui}</AuthProvider>
    </MemoryRouter>,
  );
}

beforeEach(() => {
  vi.clearAllMocks();
  vi.mocked(useSoundEnabled).mockReturnValue([false, vi.fn()]);
  mockFetchMe();
  for (const key of [
    'home',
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
    // Failed saves stay silent and leave the unrecorded state untouched.
    expect(vi.mocked(playTap)).not.toHaveBeenCalled();
    expect(vi.mocked(vibrateTap)).not.toHaveBeenCalled();
    expect(screen.getByRole('button', { name: 'Present' })).toBeInTheDocument();
  });

  it('shows an actionable message for an expired session', async () => {
    vi.mocked(recordAttendance).mockRejectedValueOnce(new ApiError(401));
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Absent' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        'Your session has expired. Please sign in again.',
      ),
    );
    expect(screen.getByRole('button', { name: 'Present' })).toBeInTheDocument();
  });

  it('acknowledges the tap immediately with an unconfirmed saving state', async () => {
    let resolvePost!: () => void;
    vi.mocked(recordAttendance).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePost = resolve; }),
    );
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present' }));

    // Immediate: the card collapses to the optimistic present row, marked
    // as saving, and its undo control locks while the request is in flight.
    const saving = await screen.findByRole('status');
    expect(saving).toHaveTextContent('Saving…');
    expect(screen.getByText('Present')).toBeInTheDocument();
    const undo = screen.getByRole('button', {
      name: 'Undo present marking for DDCO',
    });
    expect(undo).toBeDisabled();
    expect(vi.mocked(recordAttendance)).toHaveBeenCalledTimes(1);
    expect(
      screen.queryByRole('button', { name: 'Present' }),
    ).not.toBeInTheDocument();

    resolvePost();
    await waitFor(() =>
      expect(screen.queryByText(/Saving…/)).not.toBeInTheDocument(),
    );
    expect(
      screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
    ).not.toBeDisabled();
  });

  it('failed save reverts the optimistic state without false success', async () => {
    vi.mocked(recordAttendance).mockRejectedValueOnce(new Error('network down'));
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        "Couldn't save attendance. Try again.",
      ),
    );
    // Reverted: action buttons back, no confirmed success shown.
    expect(screen.getByRole('button', { name: 'Present' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Absent' })).toBeInTheDocument();
    expect(screen.queryByText('Present today')).not.toBeInTheDocument();
    expect(vi.mocked(playTap)).not.toHaveBeenCalled();
    expect(vi.mocked(vibrateTap)).not.toHaveBeenCalled();
  });

  it('target change shows updating state until the fresh forecast lands', async () => {
    let resolvePatch!: (v: void) => void;
    vi.mocked(patchUser).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePatch = resolve; }),
    );
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: '75%' }));

    // Stale phase: new highlight, old numbers, explicit updating state.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '75%' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );
    expect((await screen.findAllByText('Updating forecast…')).length).toBeGreaterThan(0);
    expect(document.querySelector('.opacity-60')).not.toBeNull();

    // Fresh data for the new target lands: indicator clears, numbers update.
    vi.mocked(fetchHome).mockResolvedValue({ dashboard: {
      ...DASH_FIXTURE,
      target: 75,
      planningTarget: 75,
      overallPercentage: 77,
    }, today: TODAY_FIXTURE, semester: SEMESTER_FIXTURE, upcoming: { days: [] }, pending_yesterday: false, yesterday_unmarked_count: 0, yesterday_date: '2026-09-20' } as never);
    resolvePatch();

    await waitFor(() =>
      expect(screen.queryAllByText('Updating forecast…')).toHaveLength(0),
    );
    await waitFor(() => expect(screen.getByText('77')).toBeInTheDocument());
    expect(document.querySelector('.opacity-60')).toBeNull();
  });

  it('suppresses safe-to-miss while a target change is unconfirmed', async () => {
    let resolvePatch!: () => void;
    vi.mocked(patchUser).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePatch = resolve; }),
    );
    const safeToday = {
      ...TODAY_FIXTURE,
      classes: [
        {
          ...TODAY_FIXTURE.classes[0],
          can_bunk_today: true,
          below_target: false,
          after_skip_percentage: 85.7,
        },
      ],
    };
    let calls = 0;
    vi.mocked(fetchHome).mockImplementation(async () => {
      calls += 1;
      return {
        dashboard:
          calls === 1
            ? DASH_FIXTURE
            : { ...DASH_FIXTURE, target: 75, planningTarget: 75 },
        today: safeToday,
        semester: SEMESTER_FIXTURE,
        upcoming: { days: [] },
        pending_yesterday: false,
        yesterday_unmarked_count: 0,
        yesterday_date: '2026-09-20',
      } as never;
    });
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('Safe to miss')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: '75%' }));

    // Stale: the old verdict must not survive as "Safe to miss".
    await waitFor(() => expect(screen.getByText('Updating')).toBeInTheDocument());
    expect(screen.queryByText('Safe to miss')).not.toBeInTheDocument();
    expect(screen.getAllByText('Updating forecast…').length).toBeGreaterThan(0);

    resolvePatch();
    await waitFor(() =>
      expect(screen.queryAllByText('Updating forecast…')).toHaveLength(0),
    );
    await waitFor(() => expect(screen.getByText('Safe to miss')).toBeInTheDocument());
  });

  it('recovers when an older forecast response lands after rapid target changes', async () => {
    // Reproduces overlapping refetches: the first refetch is still in
    // flight when the second tap's refetch piggybacks it, so the older
    // (75) response lands after the newer (80) selection.
    let resolveGet1!: (v: unknown) => void;
    let homeCalls = 0;
    const homeWith = (dash: unknown) => ({
      dashboard: dash,
      today: TODAY_FIXTURE,
      semester: SEMESTER_FIXTURE,
      upcoming: { days: [] },
      pending_yesterday: false,
      yesterday_unmarked_count: 0,
      yesterday_date: '2026-09-20',
    });
    vi.mocked(fetchHome).mockImplementation(async () => {
      homeCalls += 1;
      if (homeCalls === 1) return homeWith(DASH_FIXTURE) as never;
      if (homeCalls === 2) return new Promise((resolve) => { resolveGet1 = resolve as (v: unknown) => void; }) as never;
      return homeWith({ ...DASH_FIXTURE, target: 80, planningTarget: 80, overallPercentage: 82 }) as never;
    });
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: '75%' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '75%' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );

    // Second tap while the first refetch is still in flight.
    fireEvent.click(screen.getByRole('button', { name: '80%' }));
    await waitFor(() =>
      expect(screen.getByRole('button', { name: '80%' })).toHaveAttribute(
        'aria-pressed',
        'true',
      ),
    );

    // Older response wins the race: 75-data arrives after selecting 80.
    resolveGet1(homeWith({ ...DASH_FIXTURE, target: 80, planningTarget: 80, overallPercentage: 82 }));

    // Must converge on the latest selection, not stick on "updating".
    await waitFor(() =>
      expect(screen.queryAllByText('Updating forecast…')).toHaveLength(0),
    );
    await waitFor(() => expect(screen.getByText('82')).toBeInTheDocument());
    expect(screen.getByRole('button', { name: '80%' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    // Bounded: fetch count stabilizes after convergence — no storm.
    // (The exact count depends on scheduler interleaving: overlapping
    // refetches share one in-flight request, and the heal fires at most
    // once per distinct stale target, so this settles quickly.)
    await waitFor(() =>
      expect(vi.mocked(fetchHome).mock.calls.length).toBeGreaterThan(0),
    );
    const settled = vi.mocked(fetchHome).mock.calls.length;
    await new Promise((r) => setTimeout(r, 100));
    expect(vi.mocked(fetchHome).mock.calls.length).toBe(settled);
  });

  it('target failure shows an error and reverts the highlight', async () => {
    vi.mocked(patchUser).mockRejectedValueOnce(new Error('offline'));
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: '75%' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent(
        'Failed to save target. Please try again.',
      ),
    );
    expect(screen.getByRole('button', { name: '85%' })).toHaveAttribute(
      'aria-pressed',
      'true',
    );
    expect(screen.queryByText('Updating forecast…')).not.toBeInTheDocument();
  });

  it('saved attendance collapses to a confirmed row with a checkmark', async () => {
    mockTodayFlipToPresent();
    const { container } = renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present' }));

    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
      ).toBeInTheDocument(),
    );
    expect(screen.getByText('Present')).toBeInTheDocument();
    expect(container.querySelector('.lucide-check')).not.toBeNull();
  });

  it('acknowledges the tap immediately, before the save resolves', async () => {
    vi.mocked(useSoundEnabled).mockReturnValue([true, vi.fn()]);
    let resolvePost!: () => void;
    vi.mocked(recordAttendance).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePost = resolve; }),
    );
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present' }));

    // Same interaction cycle: primed, ticked and vibrated before the
    // network promise settles.
    expect(vi.mocked(primeAudio)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(playTap)).toHaveBeenCalledWith('present');
    expect(vi.mocked(vibrateTap)).toHaveBeenCalledWith('present');
    expect(screen.getByText('Saving…')).toBeInTheDocument();

    resolvePost();
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
      ).toBeInTheDocument(),
    );
    // Confirmation must not replay the tap feedback.
    expect(vi.mocked(playTap)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(vibrateTap)).toHaveBeenCalledTimes(1);
  });

  it('ignores a same-tick double tap before the disabled state renders', async () => {
    let resolvePost!: () => void;
    vi.mocked(recordAttendance).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePost = resolve; }),
    );
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    const present = screen.getByRole('button', { name: 'Present' });
    fireEvent.click(present);
    fireEvent.click(present);

    expect(vi.mocked(recordAttendance)).toHaveBeenCalledTimes(1);
    resolvePost();
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
      ).toBeInTheDocument(),
    );
  });

  it('uses a distinct restrained tone for absent', async () => {
    vi.mocked(useSoundEnabled).mockReturnValue([true, vi.fn()]);
    mockTodayFlipToPresent();
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Absent' }));

    expect(vi.mocked(playTap)).toHaveBeenCalledWith('absent');
    expect(vi.mocked(vibrateTap)).toHaveBeenCalledWith('absent');
  });

  it('stays silent when sound is off', async () => {
    mockTodayFlipToPresent();
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: 'Present' }));

    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
      ).toBeInTheDocument(),
    );
    expect(vi.mocked(playTap)).not.toHaveBeenCalled();
    expect(vi.mocked(primeAudio)).not.toHaveBeenCalled();
    expect(vi.mocked(vibrateTap)).not.toHaveBeenCalled();
  });

  it('acknowledges a target change immediately', async () => {
    vi.mocked(useSoundEnabled).mockReturnValue([true, vi.fn()]);
    let resolvePatch!: (v: void) => void;
    vi.mocked(patchUser).mockImplementation(
      () => new Promise<void>((resolve) => { resolvePatch = resolve; }),
    );
    let homeCalls = 0;
    vi.mocked(fetchHome).mockImplementation(async () => {
      homeCalls += 1;
      return {
        dashboard: homeCalls === 1
          ? DASH_FIXTURE
          : { ...DASH_FIXTURE, target: 75, planningTarget: 75 },
        today: TODAY_FIXTURE,
        semester: SEMESTER_FIXTURE,
        upcoming: { days: [] },
        pending_yesterday: false,
        yesterday_unmarked_count: 0,
        yesterday_date: '2026-09-20',
      } as never;
    });
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    fireEvent.click(screen.getByRole('button', { name: '75%' }));

    expect(vi.mocked(playTap)).toHaveBeenCalledWith('neutral');
    expect(vi.mocked(vibrateTap)).toHaveBeenCalledWith('neutral');
    resolvePatch();
    await waitFor(() =>
      expect(screen.queryAllByText('Updating forecast…')).toHaveLength(0),
    );
    expect(vi.mocked(playTap)).toHaveBeenCalledTimes(1);
  });

});

describe('dashboard hero status', () => {
  function dashSubject(overrides: Record<string, unknown>) {
    return {
      id: 'subj-x',
      name: 'Subj',
      code: '',
      attended: 0,
      total: 0,
      percentage: 0,
      target: 85,
      safeBunks: 0,
      status: 'safe',
      ...overrides,
    };
  }

  function dashWith(subjects: Record<string, unknown>[], dangerCount: number) {
    return {
      ...DASH_FIXTURE,
      subjects,
      dangerCount,
      totalSubjects: subjects.length,
      totalConducted: 20,
      totalPresent: 16,
    };
  }

  it('shows danger status with the exact backend below-goal count', async () => {
    vi.mocked(fetchHome).mockResolvedValue({
      dashboard: dashWith(
        [
          dashSubject({ id: 'a', name: 'A', status: 'danger', total: 20, belowTarget: true }),
          dashSubject({ id: 'b', name: 'B', status: 'danger', total: 20, belowTarget: true }),
          dashSubject({ id: 'c', name: 'C', status: 'safe', total: 20, safeBunks: 1 }),
        ],
        2,
      ),
      today: TODAY_FIXTURE, semester: SEMESTER_FIXTURE, upcoming: { days: [] },
      pending_yesterday: false, yesterday_unmarked_count: 0, yesterday_date: '2026-09-20',
    } as never);
    renderWithAuth(<Dashboard />);

    await waitFor(() =>
      expect(
        screen.getByText('2 subjects below your 85% goal'),
      ).toBeInTheDocument(),
    );
    expect(
      screen.getByText('2 subjects below your 85% goal').className,
    ).toMatch('text-danger');
    expect(screen.queryByText(/On track for your/)).not.toBeInTheDocument();
  });

  it('falls back to the phase requirement when an older backend omits below_target', async () => {
    vi.mocked(fetchHome).mockResolvedValue({
      dashboard: dashWith(
        [dashSubject({ id: 'a', name: 'A', status: 'danger', total: 20 })],
        1,
      ),
      today: TODAY_FIXTURE, semester: SEMESTER_FIXTURE, upcoming: { days: [] },
      pending_yesterday: false, yesterday_unmarked_count: 0, yesterday_date: '2026-09-20',
    } as never);
    renderWithAuth(<Dashboard />);

    await waitFor(() =>
      expect(
        screen.getByText('1 subject below the 85% requirement'),
      ).toBeInTheDocument(),
    );
    expect(
      screen.getByText('1 subject below the 85% requirement').className,
    ).toMatch('text-danger');
  });

  it('shows near-goal status when nothing is below goal', async () => {
    vi.mocked(fetchHome).mockResolvedValue({
      dashboard: dashWith(
        [dashSubject({ id: 'a', name: 'A', status: 'safe', total: 20, safeBunks: 0, belowTarget: false })],
        0,
      ),
      today: TODAY_FIXTURE, semester: SEMESTER_FIXTURE, upcoming: { days: [] },
      pending_yesterday: false, yesterday_unmarked_count: 0, yesterday_date: '2026-09-20',
    } as never);
    renderWithAuth(<Dashboard />);

    await waitFor(() =>
      expect(screen.getByText('1 subject near your 85% goal')).toBeInTheDocument(),
    );
    expect(screen.getByText('1 subject near your 85% goal').className).toMatch('text-warn');
  });

  it('shows safe status when every subject is above goal with allowance', async () => {
    renderWithAuth(<Dashboard />);

    await waitFor(() =>
      expect(screen.getByText('On track for your 85% goal')).toBeInTheDocument(),
    );
    expect(screen.getByText('On track for your 85% goal').className).toMatch('text-safe');
  });

  it('shows no status line when there is nothing to judge', async () => {
    vi.mocked(fetchHome).mockResolvedValue({
      dashboard: {
        ...DASH_FIXTURE,
        subjects: [],
        dangerCount: 0,
        totalSubjects: 0,
        totalConducted: 0,
        totalPresent: 0,
        overallPercentage: 0,
      },
      today: TODAY_FIXTURE, semester: SEMESTER_FIXTURE, upcoming: { days: [] },
      pending_yesterday: false, yesterday_unmarked_count: 0, yesterday_date: '2026-09-20',
    } as never);
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('Today')).toBeInTheDocument());
    expect(screen.queryByText(/On track for your/)).not.toBeInTheDocument();
    expect(screen.queryByText(/below your .* goal/)).not.toBeInTheDocument();
    expect(screen.queryByText(/near your .* goal/)).not.toBeInTheDocument();
    expect(screen.queryByText(/borderline/i)).not.toBeInTheDocument();
  });
});

describe('complete yesterday nudge', () => {
  it('appears when yesterday has unmarked sessions', async () => {
    mockDashboardApi({ pending_yesterday: true, yesterday_unmarked_count: 1 });
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.getByText('Complete yesterday')).toBeInTheDocument();
    expect(screen.getByText('1 class unmarked')).toBeInTheDocument();
    expect(
      screen.getByRole('button', { name: /Complete yesterday/ }),
    ).toBeInTheDocument();
  });

  it('stays hidden when everything is already marked', async () => {
    mockDashboardApi({ pending_yesterday: false, yesterday_unmarked_count: 0 });
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.queryByText('Complete yesterday')).not.toBeInTheDocument();
  });

  it('stays hidden when yesterday had no classes', async () => {
    mockDashboardApi({ pending_yesterday: false, yesterday_unmarked_count: 0 });
    renderWithAuth(<Dashboard />);

    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    expect(screen.queryByText('Complete yesterday')).not.toBeInTheDocument();
  });
});

describe('today undo marking', () => {
  function mockRecordedHome() {
    vi.mocked(fetchHome).mockResolvedValue({
      dashboard: DASH_FIXTURE,
      today: {
        ...TODAY_FIXTURE,
        classes: [{ ...TODAY_FIXTURE.classes[0], recorded_status: 'present' }],
      },
      semester: SEMESTER_FIXTURE,
      upcoming: { days: [] },
      pending_yesterday: false,
      yesterday_unmarked_count: 0,
      yesterday_date: '2026-09-20',
    } as never);
  }

  it('recorded card offers undo; tap deletes and restores action buttons', async () => {
    mockRecordedHome();
    renderWithAuth(<Dashboard />);

    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
      ).toBeInTheDocument(),
    );
    const undo = screen.getByRole('button', { name: 'Undo present marking for DDCO' });
    fireEvent.click(undo);

    await waitFor(() =>
      expect(vi.mocked(deleteAttendance)).toHaveBeenCalledWith(
        'ddco',
        TODAY_FIXTURE.date,
      ),
    );
    expect(vi.mocked(deleteAttendance)).toHaveBeenCalledTimes(1);
    expect(vi.mocked(recordAttendance)).not.toHaveBeenCalled();
    // Unmarked again: Present/Absent return, verdict advisory text returns.
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Present' })).toBeInTheDocument(),
    );
    expect(screen.getByRole('button', { name: 'Absent' })).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Undo present marking for DDCO' }),
    ).not.toBeInTheDocument();
  });

  it('failed undo restores the recorded card with an error', async () => {
    vi.mocked(deleteAttendance).mockRejectedValueOnce(new Error('offline'));
    mockRecordedHome();
    renderWithAuth(<Dashboard />);

    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Undo present marking for DDCO' }));

    await waitFor(() =>
      expect(screen.getByRole('alert')).toHaveTextContent("Couldn't undo. Try again."),
    );
    expect(
      screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
    ).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: 'Present' }),
    ).not.toBeInTheDocument();
  });

  it('undo acknowledges the tap immediately when enabled', async () => {
    vi.mocked(useSoundEnabled).mockReturnValue([true, vi.fn()]);
    mockRecordedHome();
    renderWithAuth(<Dashboard />);

    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Undo present marking for DDCO' }));

    expect(vi.mocked(playTap)).toHaveBeenCalledWith('neutral');
    expect(vi.mocked(vibrateTap)).toHaveBeenCalledWith('neutral');
    await waitFor(() =>
      expect(screen.getByRole('button', { name: 'Present' })).toBeInTheDocument(),
    );
    expect(vi.mocked(playTap)).toHaveBeenCalledTimes(1);
  });

  it('totals refresh after an undo via dashboard refetch', async () => {
    mockRecordedHome();
    renderWithAuth(<Dashboard />);

    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
      ).toBeInTheDocument(),
    );
    const callsBefore = vi.mocked(fetchHome).mock.calls.length;
    fireEvent.click(screen.getByRole('button', { name: 'Undo present marking for DDCO' }));

    await waitFor(() =>
      expect(vi.mocked(fetchHome).mock.calls.length).toBeGreaterThan(callsBefore),
    );
  });

  it('tracks in-flight marks per subject, not globally', async () => {
    const mathClass = {
      ...TODAY_FIXTURE.classes[0],
      subject_id: 'math', subject_name: 'Math', start_time: '10:00',
    };
    vi.mocked(fetchHome).mockResolvedValue({
      dashboard: {
        ...DASH_FIXTURE,
        subjects: [
          ...DASH_FIXTURE.subjects,
          { ...DASH_FIXTURE.subjects[0], id: 'math', name: 'Math' },
        ],
      },
      today: {
        ...TODAY_FIXTURE,
        classes: [TODAY_FIXTURE.classes[0], mathClass],
      },
      semester: SEMESTER_FIXTURE,
      upcoming: { days: [] },
      pending_yesterday: false,
      yesterday_unmarked_count: 0,
      yesterday_date: '2026-09-20',
    } as never);

    const resolvers: Record<string, () => void> = {};
    vi.mocked(recordAttendance).mockImplementation(
      (subjectId: string) => new Promise<void>((resolve) => { resolvers[subjectId] = resolve; }),
    );

    renderWithAuth(<Dashboard />);
    await waitFor(() => expect(screen.getByText('DDCO')).toBeInTheDocument());
    const presentButtons = screen.getAllByRole('button', { name: 'Present' });
    expect(presentButtons).toHaveLength(2);
    fireEvent.click(presentButtons[0]); // DDCO
    // The first tap collapses DDCO; Math's action buttons stay available.
    await waitFor(() =>
      expect(
        screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
      ).toBeInTheDocument(),
    );
    fireEvent.click(screen.getByRole('button', { name: 'Present' }));

    await waitFor(() => expect(Object.keys(resolvers)).toHaveLength(2));
    await act(async () => { resolvers['ddco'](); });

    // Math is still in flight; its row must keep the saving indicator and
    // keep its undo control disabled (no duplicate submission possible).
    expect(screen.getByText(/Saving…/)).toBeInTheDocument();
    const mathUndo = screen.getByRole('button', {
      name: 'Undo present marking for Math',
    });
    expect(mathUndo).toBeDisabled();
    expect(
      screen.getByRole('button', { name: 'Undo present marking for DDCO' }),
    ).not.toBeDisabled();

    await act(async () => { resolvers['math'](); });
    await waitFor(() => expect(screen.queryByText(/Saving…/)).not.toBeInTheDocument());
  });
});
