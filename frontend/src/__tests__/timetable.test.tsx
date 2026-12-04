import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within, fireEvent } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { Timetable } from '../pages/Timetable';
import { UpcomingSchedule } from '../components/dashboard/UpcomingSchedule';
import { SubjectsOverview } from '../components/dashboard/SubjectsOverview';
import { fetchWeekTimetable } from '../lib/api';
import { invalidateCache } from '../lib/useCachedQuery';
import { formatTime } from '../lib/utils';
import type { WeekTimetableResponse, TodayForecastResponse, SubjectForecast } from '../types';

vi.mock('../lib/api', () => ({
  fetchWeekTimetable: vi.fn(),
  fetchUpcomingForecast: vi.fn(),
}));

const mockedWeek = vi.mocked(fetchWeekTimetable);

function weekDay(
  dow: number,
  name: string,
  classes: WeekTimetableResponse['days'][number]['classes'],
  overrides: Partial<Pick<WeekTimetableResponse['days'][number], 'is_holiday' | 'is_override' | 'effective_day'>> = {},
): WeekTimetableResponse['days'][number] {
  return { day_of_week: dow, day_name: name, is_holiday: false, is_override: false, effective_day: null, classes, ...overrides };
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
  invalidateCache('week-timetable');
});

describe('Timetable page (weekly only)', () => {
  it('renders Monday–Saturday classes and an empty Sunday', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    const { container } = renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('Monday')).toBeInTheDocument());
    expect(screen.getByText('Tuesday')).toBeInTheDocument();
    expect(screen.getByText('Saturday')).toBeInTheDocument();
    expect(screen.getByText('Sunday')).toBeInTheDocument();
    expect(screen.getAllByText('Math').length).toBeGreaterThanOrEqual(2);
    const sundayCard = screen.getByText('Sunday').closest('div')?.parentElement;
    expect(sundayCard && within(sundayCard).getByText('No attendance classes.')).toBeInTheDocument();
    expect(container.textContent).not.toMatch(/Project(?! Management Lab)|Club|Music|Yoga|Event/);
  });

  it('A2 student sees only the A2 lab (batch isolation, backend-resolved)', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('DSA Lab')).toBeInTheDocument());
    expect(screen.queryByText('Project Management Lab')).not.toBeInTheDocument();
    expect(screen.queryByText('Java Lab')).not.toBeInTheDocument();
    expect(screen.getAllByText(/Batch A2/).length).toBeGreaterThanOrEqual(2);
  });

  it('A1 student sees only the A1 lab', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A1'));
    renderWithRouter(<Timetable />);

    await waitFor(() =>
      expect(screen.getByText('Project Management Lab')).toBeInTheDocument(),
    );
    expect(screen.queryByText('DSA Lab')).not.toBeInTheDocument();
    expect(screen.getAllByText(/Batch A1/).length).toBeGreaterThanOrEqual(2);
  });

  it('has no date picker', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    const { container } = renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('Monday')).toBeInTheDocument());
    expect(container.querySelector('input[type="date"]')).toBeNull();
  });

  it('shows holiday message for a holiday with no classes', async () => {
    const payload = weekPayload('A2');
    payload.days[0] = weekDay(0, 'Monday', [], { is_holiday: true });
    mockedWeek.mockResolvedValue(payload);
    renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('Monday')).toBeInTheDocument());
    const mondayCard = screen.getByText('Monday').closest('div')?.parentElement;
    expect(mondayCard && within(mondayCard).getByText('Holiday — no attendance classes.')).toBeInTheDocument();
  });

  it('shows generic no-classes message for a non-holiday empty day', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('Sunday')).toBeInTheDocument());
    const sundayCard = screen.getByText('Sunday').closest('div')?.parentElement;
    expect(sundayCard && within(sundayCard).getByText('No attendance classes.')).toBeInTheDocument();
  });
});

describe('UpcomingSchedule (date-resolved)', () => {
  function buildDays() {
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
    return days;
  }

  it('shows override labels instead of the plain weekday timetable', async () => {
    const days = buildDays();
    render(<UpcomingSchedule days={days} />);

    expect(screen.getByText('Saturday timetable')).toBeInTheDocument();
    expect(screen.queryByText('Tuesday timetable')).not.toBeInTheDocument();
  });

  it('shows holiday and blackout states with no classes', async () => {
    const days = buildDays();
    render(<UpcomingSchedule days={days} />);

    expect(screen.getByText('Holiday')).toBeInTheDocument();
    expect(screen.getByText(/IAT-1/)).toBeInTheDocument();
  });

  it('renders each resolved day with its backend classes', async () => {
    const days = buildDays();
    render(<UpcomingSchedule days={days} />);

    expect(screen.getAllByText('DDCO').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Lab').length).toBeGreaterThanOrEqual(1);
  });
});

describe('SubjectsOverview forecast semantics', () => {
  function makeSubject(overrides: Partial<SubjectForecast>): SubjectForecast {
    return {
      subject_id: 'ddco',
      name: 'DDCO',
      is_lab: false,
      present: 10,
      conducted: 20,
      current_percentage: 50,
      status: 'danger',
      planning_target: 85,
      has_data: true,
      remaining_classes: 42,
      max_future_absences: 0,
      required_remaining_attendance: 37,
      attainable: true,
      best_final_percentage: 80,
      worst_final_percentage: 23.8,
      final_percentage_if_using_budget: 75,
      can_bunk_today: false,
      after_skip_percentage: 47.6,
      below_target: true,
      next_class: null,
      ...overrides,
    };
  }

  function expand(name = 'DDCO') {
    fireEvent.click(screen.getByRole('button', { name: `${name} details` }));
  }

  it('shows remaining-to-goal, never a combined bunk budget, when recovering', () => {
    render(<SubjectsOverview subjects={[makeSubject({})]} />);
    expand();
    expect(screen.getByText('37 of 42 to reach goal')).toBeInTheDocument();
    expect(screen.getByText('Remaining to goal')).toBeInTheDocument();
    expect(screen.queryByText(/Can miss/)).not.toBeInTheDocument();
  });

  it('shows the semester allowance only when above goal', () => {
    render(
      <SubjectsOverview
        subjects={[
          makeSubject({
            status: 'safe',
            below_target: false,
            can_bunk_today: true,
            max_future_absences: 5,
            next_class: {
              date: '2026-09-22',
              start_time: '10:00',
              end_time: '11:00',
              room: 'Room 301',
            },
          }),
        ]}
      />,
    );
    expand();
    expect(screen.getByText('Can miss 5 of 42')).toBeInTheDocument();
    expect(screen.getByText('Semester allowance')).toBeInTheDocument();
    expect(screen.queryByText(/to reach goal/)).not.toBeInTheDocument();
  });

  it('says the goal is out of reach instead of inventing a budget', () => {
    render(<SubjectsOverview subjects={[makeSubject({ attainable: false })]} />);
    expand();
    expect(screen.getByText('Goal out of reach')).toBeInTheDocument();
    expect(screen.queryByText(/Can miss/)).not.toBeInTheDocument();
  });

  it('never offers safe-to-miss without an upcoming class', () => {
    render(
      <SubjectsOverview
        subjects={[
          makeSubject({
            below_target: false,
            can_bunk_today: true,
            next_class: null,
          }),
        ]}
      />,
    );
    expand();
    expect(screen.getByText('No upcoming class')).toBeInTheDocument();
    expect(screen.queryByText('Safe to miss')).not.toBeInTheDocument();
    expect(screen.queryByText(/if missed/)).not.toBeInTheDocument();
  });

  it('shows safe-to-miss only when a next class exists', () => {
    render(
      <SubjectsOverview
        subjects={[
          makeSubject({
            below_target: false,
            can_bunk_today: true,
            next_class: {
              date: '2026-09-22',
              start_time: '10:00',
              end_time: '11:00',
              room: 'Room 301',
            },
          }),
        ]}
      />,
    );
    expand();
    expect(screen.getByText('Safe to miss')).toBeInTheDocument();
    expect(screen.getByText('47.6% if missed')).toBeInTheDocument();
  });

  it('orders near-goal/recovering before safe; alphabetical within groups', () => {
    render(
      <SubjectsOverview
        subjects={[
          makeSubject({
            subject_id: 'z',
            name: 'ZebraSafe',
            status: 'safe',
            below_target: false,
            can_bunk_today: true,
            max_future_absences: 3,
          }),
          makeSubject({
            subject_id: 'a',
            name: 'AppleAttend',
            status: 'danger',
            below_target: false,
            can_bunk_today: false,
          }),
          makeSubject({
            subject_id: 'm',
            name: 'MangoRecovering',
            status: 'borderline',
            below_target: true,
            attainable: true,
          }),
          makeSubject({
            subject_id: 'b',
            name: 'AvocadoAttend',
            status: 'danger',
            below_target: false,
            can_bunk_today: false,
          }),
        ]}
      />,
    );
    const text = document.body.textContent ?? '';
    const order = [
      'AppleAttend',
      'AvocadoAttend',
      'MangoRecovering',
      'ZebraSafe',
    ].map((n) => text.indexOf(n));
    expect(order.every((i) => i >= 0)).toBe(true);
    expect([...order].sort((x, y) => x - y)).toEqual(order);
  });
});

describe('formatTime', () => {
  it('formats midnight as "12 AM"', () => {
    expect(formatTime('00:00:00')).toBe('12 AM');
  });

  it('formats midnight with minutes as "12:30 AM"', () => {
    expect(formatTime('00:30:00')).toBe('12:30 AM');
  });

  it('formats morning times', () => {
    expect(formatTime('08:00:00')).toBe('8 AM');
    expect(formatTime('10:20:00')).toBe('10:20 AM');
  });

  it('formats noon as "12 PM"', () => {
    expect(formatTime('12:00:00')).toBe('12 PM');
  });

  it('formats afternoon and evening times', () => {
    expect(formatTime('13:00:00')).toBe('1 PM');
    expect(formatTime('14:30:00')).toBe('2:30 PM');
    expect(formatTime('23:59:00')).toBe('11:59 PM');
  });

  it('handles input without seconds', () => {
    expect(formatTime('08:00')).toBe('8 AM');
    expect(formatTime('10:20')).toBe('10:20 AM');
  });

  it('returns empty string for empty or null input', () => {
    expect(formatTime('')).toBe('');
    expect(formatTime(null as unknown as string)).toBe('');
  });

  it('returns raw string for non-numeric input', () => {
    expect(formatTime('abc')).toBe('abc');
  });

  it('returns raw string for invalid hour range', () => {
    expect(formatTime('25:00:00')).toBe('25:00:00');
    expect(formatTime('-1:00:00')).toBe('-1:00:00');
  });
});

describe('Timetable batch labels', () => {
  it('shows "All batches" for theory classes', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('Monday')).toBeInTheDocument());
    const allBatches = screen.getAllByText(/All batches/);
    expect(allBatches.length).toBeGreaterThanOrEqual(2);
  });

  it('shows batch-specific label for lab classes', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('DSA Lab')).toBeInTheDocument());
    const batchLabels = screen.getAllByText(/Batch A2/);
    expect(batchLabels.length).toBeGreaterThanOrEqual(1);
  });

  it('shows room and batch on separate line from subject name', async () => {
    mockedWeek.mockResolvedValue(weekPayload('A2'));
    renderWithRouter(<Timetable />);

    await waitFor(() => expect(screen.getByText('Monday')).toBeInTheDocument());
    expect(screen.getAllByText('Room 301 · All batches').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Room 301 · Batch A2').length).toBeGreaterThanOrEqual(1);
  });
});
