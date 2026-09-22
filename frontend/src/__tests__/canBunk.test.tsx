import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent } from '@testing-library/react';
import { TodayClassCard } from '../components/dashboard/TodayClassCard';
import type { TodayClass, SubjectAttendance, TodayForecastClass } from '../types';

/**
 * canBunk comes from the backend engine (/api/forecast/today):
 *   canBunk = recorded === "present" ? true
 *           : recorded === "absent"  ? false
 *           : backend can_bunk_today   (P/(C+1) >= target, exact)
 *
 * afterSkipPercentage + reason are backend-computed display values.
 * No attendance math lives in TypeScript.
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
  backend: Partial<Pick<TodayForecastClass, 'can_bunk_today' | 'recorded_status' | 'after_skip_percentage' | 'reason'>> = {},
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

  it('shows decision message (bunkReason) and present/absent buttons when not recorded', () => {
    const cls = makeClass(
      { attended: 18, total: 20, safeBunks: 1 },
      { can_bunk_today: true, after_skip_percentage: 85.7, reason: 'Skipping drops to 85.7% (target 85%)' },
    );
    renderCard(cls);
    expect(screen.getByText('Skipping drops to 85.7% (target 85%)')).toBeInTheDocument();
    expect(screen.getByText('Present')).toBeInTheDocument();
    expect(screen.getByText('Absent')).toBeInTheDocument();
  });

  it('shows danger decision message when backend says unsafe', () => {
    const cls = makeClass(
      { attended: 18, total: 21, safeBunks: 0 },
      { can_bunk_today: false, after_skip_percentage: 81.8, reason: 'Skipping drops to 81.8% — below target 85%' },
    );
    renderCard(cls);
    expect(screen.getByText('Skipping drops to 81.8% — below target 85%')).toBeInTheDocument();
  });

  it('shows recorded badge when present', () => {
    const cls = makeClass(
      { attended: 18, total: 20, safeBunks: 1 },
      { can_bunk_today: true, recorded_status: 'present' },
    );
    renderCard(cls);
    expect(screen.getByText('Present today')).toBeInTheDocument();
    expect(screen.queryByText('Absent today')).not.toBeInTheDocument();
  });

  it('shows recorded badge when absent', () => {
    const cls = makeClass(
      { attended: 18, total: 20, safeBunks: 1 },
      { can_bunk_today: true, recorded_status: 'absent' },
    );
    renderCard(cls);
    expect(screen.getByText('Absent today')).toBeInTheDocument();
    expect(screen.queryByText('Present today')).not.toBeInTheDocument();
  });

  it('shows default message when no reason provided', () => {
    const cls = makeClass(
      { attended: 0, total: 0, safeBunks: 0 },
      { can_bunk_today: false, reason: '' },
    );
    renderCard(cls);
    expect(screen.getByText('You need to attend this class')).toBeInTheDocument();
  });

  it('recorded verdict is static without an undo handler', () => {
    const cls = makeClass(
      { attended: 18, total: 20, safeBunks: 1 },
      { can_bunk_today: true, recorded_status: 'present' },
    );
    renderCard(cls);
    expect(screen.getByText('Present today')).toBeInTheDocument();
    expect(
      screen.queryByRole('button', { name: /Undo/ }),
    ).not.toBeInTheDocument();
  });

  it('recorded verdict is tappable to undo when a handler is provided', () => {
    const onUndo = vi.fn();
    const cls = makeClass(
      { attended: 18, total: 20, safeBunks: 1 },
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
    expect(screen.getByText('Present today')).toBeInTheDocument();
    fireEvent.click(undo);
    expect(onUndo).toHaveBeenCalledTimes(1);
    expect(onUndo).toHaveBeenCalledWith('subj-1');
  });

  it('undo affordance is absent while unrecorded', () => {
    const onUndo = vi.fn();
    const cls = makeClass(
      { attended: 18, total: 20, safeBunks: 1 },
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

  it('borderline subject with a safe verdict gets amber treatment, not green', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1, status: 'borderline' },
      { can_bunk_today: true, after_skip_percentage: 85.7, reason: 'Skipping drops to 85.7% (target 85%)' },
    );
    const { container } = renderCard(cls);
    expect(container.querySelector('.nb-card-warn')).not.toBeNull();
    expect(container.querySelector('.nb-card-safe')).toBeNull();
    expect(screen.getByText('Borderline')).toBeInTheDocument();
    expect(screen.getByText('Skipping drops to 85.7% (target 85%)')).toBeInTheDocument();
  });

  it('borderline subject with an unsafe verdict stays red', () => {
    const cls = makeClass(
      { attended: 18, total: 21, percentage: 85.7, safeBunks: 0, status: 'borderline' },
      { can_bunk_today: false, after_skip_percentage: 81.8, reason: 'Skipping drops to 81.8% — below target 85%' },
    );
    const { container } = renderCard(cls);
    expect(container.querySelector('.nb-card-danger')).not.toBeNull();
    expect(container.querySelector('.nb-card-warn')).toBeNull();
    expect(screen.queryByText('Borderline')).not.toBeInTheDocument();
  });

  it('recorded borderline subject keeps its record state, not amber', () => {
    const cls = makeClass(
      { attended: 18, total: 20, percentage: 90, safeBunks: 1, status: 'borderline' },
      { can_bunk_today: true, recorded_status: 'present' },
    );
    const { container } = renderCard(cls);
    expect(container.querySelector('.nb-card-warn')).toBeNull();
    expect(screen.getByText('Present today')).toBeInTheDocument();
    expect(screen.queryByText('Borderline')).not.toBeInTheDocument();
  });
});
