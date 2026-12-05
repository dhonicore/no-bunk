import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { TodayClassCard } from '../components/dashboard/TodayClassCard';
import type {
  TodayClass,
  SubjectAttendance,
  SubjectForecast,
  TodayForecastClass,
} from '../types';

/**
 * canBunk comes from the backend engine (/api/forecast/today):
 *   canBunk = recorded === "present" ? true
 *           : recorded === "absent"  ? false
 *           : backend can_bunk_today   (P/(C+1) >= target, exact)
 *
 * afterSkipPercentage, belowTarget, and reason are backend-computed display
 * values. No attendance math lives in TypeScript.
 */

function makeSubject(overrides: Partial<SubjectAttendance> = {}): SubjectAttendance {
  return {
    id: 'subj-1',
    name: 'DSA',
    code: '',
    attended: 0,
    total: 0,
    percentage: 0,
    target: 85,
    safeBunks: 0,
    status: 'danger',
    ...overrides,
  };
}

function joinVerdict(
  backend: Pick<TodayForecastClass, 'can_bunk_today' | 'recorded_status'>,
): { canBunk: boolean; recordedStatus: 'present' | 'absent' | null } {
  const recordedStatus = backend.recorded_status;
  const canBunk =
    recordedStatus === 'present'
      ? true
      : recordedStatus === 'absent'
        ? false
        : backend.can_bunk_today;
  return { canBunk, recordedStatus };
}

function makeClass(
  subjectOverrides: Partial<SubjectAttendance> = {},
  backend: Partial<
    Pick<
      TodayForecastClass,
      'can_bunk_today' | 'recorded_status' | 'after_skip_percentage' | 'reason' | 'below_target'
    >
  > = {},
  forecast: SubjectForecast | null = null,
): TodayClass {
  const subject = makeSubject(subjectOverrides);
  const { canBunk, recordedStatus } = joinVerdict({
    can_bunk_today: backend.can_bunk_today ?? false,
    recorded_status: backend.recorded_status ?? null,
  });
  return {
    id: 'class-1',
    subject,
    time: '10:00',
    endTime: '11:00',
    room: 'Room 301',
    canBunk,
    recordedStatus,
    afterSkipPercentage: backend.after_skip_percentage ?? 0,
    bunkReason: backend.reason ?? '',
    belowTarget: backend.below_target,
    forecast,
  };
}

function makeForecast(overrides: Partial<SubjectForecast> = {}): SubjectForecast {
  return {
    subject_id: 'subj-1',
    name: 'DSA',
    is_lab: false,
    present: 96,
    conducted: 113,
    current_percentage: 85,
    status: 'danger',
    has_data: true,
    remaining_classes: 20,
    max_future_absences: 0,
    required_remaining_attendance: 3,
    attainable: true,
    best_final_percentage: 88,
    worst_final_percentage: 72,
    final_percentage_if_using_budget: 85,
    can_bunk_today: false,
    after_skip_percentage: 84.2,
    below_target: true,
    next_class: null,
    ...overrides,
  };
}

describe('canBunk verdict (backend-driven)', () => {
  it('18/20 at 85% → backend can_bunk_today=true → canBunk=true', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1, status: 'borderline' },
      { can_bunk_today: true, after_skip_percentage: 85.7, reason: 'Skipping drops to 85.7% (target 85%)' },
    );
    expect(cls.canBunk).toBe(true);
    expect(cls.afterSkipPercentage).toBe(85.7);
  });

  it('18/21 at 85% → backend can_bunk_today=false → canBunk=false', () => {
    const cls = makeClass(
      { attended: 18, total: 21, percentage: 85.7, safeBunks: 0, status: 'borderline' },
      { can_bunk_today: false, after_skip_percentage: 81.8, reason: 'Skipping drops to 81.8% — below target 85%' },
    );
    expect(cls.canBunk).toBe(false);
    expect(cls.afterSkipPercentage).toBe(81.8);
  });

  it('0/0 (no data) → can_bunk_today=false with no-data reason', () => {
    const cls = makeClass(
      { attended: 0, total: 0, percentage: 0, safeBunks: 0 },
      { can_bunk_today: false, after_skip_percentage: 0, reason: 'No attendance recorded yet' },
    );
    expect(cls.canBunk).toBe(false);
    expect(cls.bunkReason).toBe('No attendance recorded yet');
  });

  it('already recorded as present → canBunk=true regardless of verdict', () => {
    const cls = makeClass(
      { attended: 17, total: 21, percentage: 81, safeBunks: 0, status: 'danger' },
      { can_bunk_today: false, recorded_status: 'present' },
    );
    expect(cls.canBunk).toBe(true);
  });

  it('already recorded as absent → canBunk=false', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1, status: 'borderline' },
      { can_bunk_today: true, recorded_status: 'absent' },
    );
    expect(cls.canBunk).toBe(false);
  });
});

describe('TodayClassCard rendering', () => {
  function renderCard(classItem: TodayClass) {
    return render(
      <TodayClassCard
        classItem={classItem}
        index={0}
        isRecording={false}
        onRecord={() => {}}
      />,
    );
  }

  it('shows Safe to miss with projected attendance and actions when not recorded', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1 },
      {
        can_bunk_today: true,
        after_skip_percentage: 85.7,
        reason: 'Skipping drops to 85.7% (target 85%)',
        below_target: false,
      },
    );
    renderCard(cls);
    expect(screen.getByText('Safe to miss')).toBeInTheDocument();
    expect(
      screen.getByText('Still 85.7% after this class — above your 85% goal.'),
    ).toBeInTheDocument();
    expect(screen.getByText('Present')).toBeInTheDocument();
    expect(screen.getByText('Absent')).toBeInTheDocument();
  });

  it('shows Attend with the backend projected reason when unsafe', () => {
    const cls = makeClass(
      { attended: 18, total: 21, percentage: 85.7, safeBunks: 0 },
      {
        can_bunk_today: false,
        after_skip_percentage: 81.8,
        reason: 'Skipping drops to 81.8% — below target 85%',
        below_target: false,
      },
    );
    renderCard(cls);
    expect(screen.getByText('Attend')).toBeInTheDocument();
    expect(screen.getByText('Skipping drops to 81.8% — below target 85%')).toBeInTheDocument();
  });

  it('shows Recovering when the exact backend flag says below goal', () => {
    const cls = makeClass(
      { attended: 96, total: 113, percentage: 85, safeBunks: 0 },
      {
        can_bunk_today: false,
        after_skip_percentage: 84.2,
        reason: 'Skipping drops to 84.2% — below target 85%',
        below_target: true,
      },
      makeForecast(),
    );
    const { container } = renderCard(cls);
    expect(screen.getByText('Recovering')).toBeInTheDocument();
    expect(
      screen.getByText('Attend 3 of 20 remaining classes to get back to 85%.'),
    ).toBeInTheDocument();
    expect(container.querySelector('.nb-card-warn')).not.toBeNull();
  });

  it('never shows Safe to miss when there is no attendance data', () => {
    const cls = makeClass(
      { attended: 0, total: 0, percentage: 0, safeBunks: 0 },
      { can_bunk_today: true, after_skip_percentage: 0, reason: '' },
    );
    const { container } = renderCard(cls);
    expect(screen.getByText('Attend')).toBeInTheDocument();
    expect(screen.queryByText('Safe to miss')).not.toBeInTheDocument();
    expect(
      screen.getByText(
        'No attendance recorded yet. Mark this class to start tracking.',
      ),
    ).toBeInTheDocument();
    expect(container.querySelector('.nb-card-safe')).toBeNull();
  });

  it('never shows Safe to miss when the exact below_target flag is missing', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1 },
      { can_bunk_today: true, after_skip_percentage: 85.7, reason: '' },
    );
    const { container } = renderCard(cls);
    expect(screen.getByText('Attend')).toBeInTheDocument();
    expect(screen.queryByText('Safe to miss')).not.toBeInTheDocument();
    expect(
      screen.getByText('Attendance status is updating. Check again before skipping.'),
    ).toBeInTheDocument();
    expect(container.querySelector('.nb-card-safe')).toBeNull();
  });

  it('never shows Safe to miss when the exact below_target flag is null', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1 },
      {
        can_bunk_today: true,
        after_skip_percentage: 85.7,
        reason: '',
        below_target: null as unknown as boolean,
      },
    );
    renderCard(cls);
    expect(screen.getByText('Attend')).toBeInTheDocument();
    expect(screen.queryByText('Safe to miss')).not.toBeInTheDocument();
  });

  it('shows Updating and never Safe to miss while the goal forecast is stale', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1 },
      { can_bunk_today: true, after_skip_percentage: 85.7, reason: '' },
    );
    const { container } = render(
      <TodayClassCard
        classItem={cls}
        index={0}
        isRecording={false}
        stale
        onRecord={() => {}}
      />,
    );
    expect(screen.getByText('Updating')).toBeInTheDocument();
    expect(screen.queryByText('Safe to miss')).not.toBeInTheDocument();
    expect(
      screen.getByText('Checking this class against your new goal.'),
    ).toBeInTheDocument();
    expect(container.querySelector('.nb-card-safe')).toBeNull();
  });

  it('shows recorded row when present', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1 },
      { can_bunk_today: true, recorded_status: 'present' },
    );
    renderCard(cls);
    expect(screen.getByText('Present')).toBeInTheDocument();
    expect(screen.queryByText('Absent')).not.toBeInTheDocument();
  });

  it('shows recorded row when absent', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1 },
      { can_bunk_today: true, recorded_status: 'absent' },
    );
    renderCard(cls);
    expect(screen.getByText('Absent')).toBeInTheDocument();
    expect(screen.queryByText('Present')).not.toBeInTheDocument();
  });

  it('shows the no-data explanation instead of a fabricated reason', () => {
    const cls = makeClass(
      { attended: 0, total: 0, safeBunks: 0 },
      { can_bunk_today: false, reason: '' },
    );
    renderCard(cls);
    expect(
      screen.getByText(
        'No attendance recorded yet. Mark this class to start tracking.',
      ),
    ).toBeInTheDocument();
  });

  it('recorded verdict is static without an undo handler', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1 },
      { can_bunk_today: true, recorded_status: 'present' },
    );
    renderCard(cls);
    expect(screen.getByText('Present')).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Undo/ }),
    ).not.toBeInTheDocument();
  });

  it('recorded verdict is tappable to undo when a handler is provided', () => {
    const onUndo = vi.fn();
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1 },
      { can_bunk_today: true, recorded_status: 'present' },
    );
    render(
      <TodayClassCard
        classItem={cls}
        index={0}
        isRecording={false}
        onRecord={() => {}}
        onUndo={onUndo}
      />,
    );
    const undo = screen.getByRole('button', {
      name: 'Undo present marking for DSA',
    });
    expect(screen.getByText('Present')).toBeInTheDocument();
    fireEvent.click(undo);
    expect(onUndo).toHaveBeenCalledTimes(1);
    expect(onUndo).toHaveBeenCalledWith('subj-1');
  });

  it('undo affordance is absent while unrecorded', () => {
    const onUndo = vi.fn();
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1 },
      { can_bunk_today: true },
    );
    render(
      <TodayClassCard
        classItem={cls}
        index={0}
        isRecording={false}
        onRecord={() => {}}
        onUndo={onUndo}
      />,
    );
    expect(
      screen.queryByRole('button', { name: /Undo/ }),
    ).not.toBeInTheDocument();
    expect(screen.getByText('Present')).toBeInTheDocument();
    expect(screen.getByText('Absent')).toBeInTheDocument();
  });

  it('a safe verdict is green even when the phase status is borderline', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1, status: 'borderline' },
      {
        can_bunk_today: true,
        after_skip_percentage: 85.7,
        reason: 'Skipping drops to 85.7% (target 85%)',
        below_target: false,
      },
    );
    const { container } = renderCard(cls);
    expect(container.querySelector('.nb-card-safe')).not.toBeNull();
    expect(container.querySelector('.nb-card-warn')).toBeNull();
    expect(screen.getByText('Safe to miss')).toBeInTheDocument();
  });

  it('an unsafe verdict stays red even when the phase status is borderline', () => {
    const cls = makeClass(
      { attended: 18, total: 21, percentage: 85.7, safeBunks: 0, status: 'borderline' },
      {
        can_bunk_today: false,
        after_skip_percentage: 81.8,
        reason: 'Skipping drops to 81.8% — below target 85%',
        below_target: false,
      },
    );
    const { container } = renderCard(cls);
    expect(container.querySelector('.nb-card-danger')).not.toBeNull();
    expect(container.querySelector('.nb-card-warn')).toBeNull();
    expect(screen.getByText('Attend')).toBeInTheDocument();
  });

  it('recorded borderline subject keeps its record state, not a verdict tint', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1, status: 'borderline' },
      { can_bunk_today: true, recorded_status: 'present' },
    );
    const { container } = renderCard(cls);
    expect(container.querySelector('.nb-card-warn')).toBeNull();
    expect(screen.getByText('Present')).toBeInTheDocument();
    expect(screen.queryByText('Safe to miss')).not.toBeInTheDocument();
  });
});
