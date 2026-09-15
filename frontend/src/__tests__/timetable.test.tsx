import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { Timetable } from '../pages/Timetable';
import { UpcomingSchedule } from '../components/dashboard/UpcomingSchedule';
import { fetchWeekTimetable, fetchUpcomingForecast } from '../lib/api';
import type { WeekTimetableResponse, TodayForecastResponse } from '../types';

/**
 * Timetable + Upcoming contract:
 * - Weekly timetable renders Mon–Sun from GET /api/timetable/week.
 * - Labs are batch-resolved SERVER-side; the UI renders exactly the rows
 *   the backend returns (never another batch's lab, no frontend lab logic).
 * - Upcoming renders per-date backend-resolved schedules from a single
 *   batched GET /api/forecast/upcoming call (no more 7× individual calls).
 *   override labels, holiday and blackout states. No date picker anywhere.
 */

vi.mock('../lib/api', () => ({
  fetchWeekTimetable: vi.fn(),
  fetchUpcomingForecast: vi.fn(),
}));

const mockedWeek = vi.mocked(fetchWeekTimetable);
const mockedUpcoming = vi.mocked(fetchUpcomingForecast);

function weekDay(
  dow: number,
  name: string,
  classes: WeekTimetableResponse['days'][number]['classes'],
): WeekTimetableResponse['days'][number] {
  return { day_of_week: dow, day_name: name, classes };
}

function cls(
  subject_id: string,
  subject_name: string,
  start_time: string,
  end_time: string,
  batch: string | null = null,
  is_lab = false,
) {
  return {
    subject_id,
    subject_name,
    is_lab,
    start_time,
    end_time,
    room: 'Room 301',
    batch,
    attendance_bearing: true,
  };
}

function weekPayload(batch: 'A1' | 'A2'): WeekTimetableResponse {
  const monLab =
    batch === 'A1'
      ? cls('pm', 'Project Management Lab', '08:00', '10:00', 'A1', true)
      : cls('dsa-lab', 'DSA Lab', '08:00', '10:00', 'A2', true);
  return {
    section: 'A',
    batch,
    semester_start: '2026-09-08',
    semester_end: '2026-12-31',
    days: [
      weekDay(0, 'Monday', [
        cls('math', 'Math', '10:20', '11:20'),
        cls('os', 'OS', '11:20', '12:20'),
        monLab,
      ]),
      weekDay(1, 'Tuesday', [
        cls('os', 'OS', '08:00', '09:00'),
        cls('math', 'Math', '09:00', '10:00'),
      ]),
      weekDay(2, 'Wednesday', [cls('dsa', 'DSA', '10:20', '11:20')]),
      weekDay(3, 'Thursday', [cls('dsa', 'DSA', '10:20', '11:20')]),
      weekDay(4, 'Friday', [cls('java', 'Java', '08:00', '09:00')]),
      weekDay(5, 'Saturday', [
        cls('math', 'Math', '08:00', '09:00'),
        cls('ddco', 'DDCO', '09:00', '10:00'),
      ]),
      weekDay(6, 'Sunday', []),
    ],
  };
}

function todayPayload(
  date: string,
  over: Partial<TodayForecastResponse> = {},
): TodayForecastResponse {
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
    classes: [],
    ...over,
  };
}

function renderWithRouter(ui: React.ReactElement) {
  return render(<MemoryRouter>{ui}</MemoryRouter>);
}

beforeEach(() => {
  vi.clearAllMocks();
});

describe('Timetable page (weekly only)', () => {
  it('renders Monday–Saturday classes and an empty Sunday', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    const { container } = renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('Monday')).toBeInTheDocument());
    expect(screen.getByText('Tuesday')).toBeInTheDocument();
    expect(screen.getByText('Saturday')).toBeInTheDocument();
    expect(screen.getByText('Sunday')).toBeInTheDocument();
    // Monday Math appears twice (Mon + Sat) — both rendered.
    expect(screen.getAllByText('Math').length).toBeGreaterThanOrEqual(2);
    // Sunday has no attendance classes.
    const sundayCard = screen.getByText('Sunday').closest('div')?.parentElement;
    expect(sundayCard && within(sundayCard).getByText('No attendance classes.')).toBeInTheDocument();
    // Attendance-only: no non-attendance activities leak through.
    expect(container.textContent).not.toMatch(/Project(?! Management Lab)|Club|Music|Yoga|Event/);
  });

  it('A2 student sees only the A2 lab (batch isolation, backend-resolved)', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('DSA Lab')).toBeInTheDocument());
    expect(screen.queryByText('Project Management Lab')).not.toBeInTheDocument();
    expect(screen.queryByText('Java Lab')).not.toBeInTheDocument();
    // Header + the lab row both carry the student's batch.
    expect(screen.getAllByText(/Batch A2/).length).toBeGreaterThanOrEqual(2);
  });

  it('A1 student sees only the A1 lab', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A1'));
    renderWithRouter(<Timetable />);

    await waitFor(() =>
      expect(screen.getByText('Project Management Lab')).toBeInTheDocument(),
    );
    expect(screen.queryByText('DSA Lab')).not.toBeInTheDocument();
    // Header + the lab row both carry the student's batch.
    expect(screen.getAllByText(/Batch A1/).length).toBeGreaterThanOrEqual(2);
  });

  it('has no date picker', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    const { container } = renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('Monday')).toBeInTheDocument());
    expect(container.querySelector('input[type="date"]')).toBeNull();
  });
});

describe('UpcomingSchedule (date-resolved)', () => {
  function mockSevenDays() {
    const tue = [
      { subject_id: 'os', subject_name: 'OS', is_lab: false, start_time: '08:00', end_time: '09:00', room: 'Room 301', batch: null, recorded_status: null, current_percentage: 66.7, after_skip_percentage: 50, can_bunk_today: false, reason: 'x' },
      { subject_id: 'jlab', subject_name: 'Java Lab', is_lab: true, start_time: '14:00', end_time: '16:00', room: 'Lab 102', batch: 'A2', recorded_status: null, current_percentage: 100, after_skip_percentage: 50, can_bunk_today: false, reason: 'x' },
    ];
    const sat = [
      { subject_id: 'math', subject_name: 'Math', is_lab: false, start_time: '08:00', end_time: '09:00', room: 'Room 301', batch: null, recorded_status: null, current_percentage: 100, after_skip_percentage: 75, can_bunk_today: false, reason: 'x' },
      { subject_id: 'ddco', subject_name: 'DDCO', is_lab: false, start_time: '09:00', end_time: '10:00', room: 'Room 301', batch: null, recorded_status: null, current_percentage: 100, after_skip_percentage: 80, can_bunk_today: false, reason: 'x' },
    ];

    const today = new Date();
    const days: TodayForecastResponse[] = [];
    for (let i = 1; i <= 7; i++) {
      const t = new Date(today);
      t.setDate(today.getDate() + i);
      const m = String(t.getMonth() + 1).padStart(2, '0');
      const d = String(t.getDate()).padStart(2, '0');
      const iso = `${t.getFullYear()}-${m}-${d}`;

      if (i === 1) {
        days.push(todayPayload(iso, { is_override: true, effective_day: 'saturday', classes: sat as never }));
      } else if (i === 2) {
        days.push(todayPayload(iso, { is_holiday: true }));
      } else if (i === 3) {
        days.push(todayPayload(iso, { is_blackout: true, blackout_title: 'IAT-1 (BE-I, III, V sem.)' }));
      } else {
        days.push(todayPayload(iso, { effective_day: 'tuesday', classes: tue as never }));
      }
    }
    mockedUpcoming.mockResolvedValue({ days });
  }

  it('shows override labels instead of the plain weekday timetable', async () => {
    mockSevenDays();
    render(<UpcomingSchedule />);

    await waitFor(() =>
      expect(screen.getByText('Saturday timetable applies')).toBeInTheDocument(),
    );
    // The override day renders Saturday subjects (backend-resolved), and
    // normal days carry no override label.
    expect(screen.queryByText('Tuesday timetable applies')).not.toBeInTheDocument();
  });

  it('shows holiday and blackout states with no classes', async () => {
    mockSevenDays();
    render(<UpcomingSchedule />);

    await waitFor(() => expect(screen.getByText(/Holiday · No classes/)).toBeInTheDocument());
    expect(screen.getByText(/IAT-1/)).toBeInTheDocument();
    expect(screen.getAllByText(/No attendance classes/).length).toBeGreaterThanOrEqual(1);
  });

  it('fetches upcoming via batched endpoint (single request, not 7 individual)', async () => {
    mockSevenDays();
    render(<UpcomingSchedule />);

    await waitFor(() => expect(mockedUpcoming).toHaveBeenCalledTimes(1));
    expect(mockedUpcoming).toHaveBeenCalledWith(7);
  });

  it('renders each resolved day with its backend classes', async () => {
    mockSevenDays();
    render(<UpcomingSchedule />);

    // Saturday subjects appear on the override day (not a real Saturday).
    await waitFor(() => expect(screen.getAllByText('DDCO').length).toBeGreaterThanOrEqual(1));
    // Batch-resolved lab from normal days renders with Lab badge.
    expect(screen.getAllByText('Lab').length).toBeGreaterThanOrEqual(1);
  });
});
