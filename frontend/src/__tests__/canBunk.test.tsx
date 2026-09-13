import { describe, it, expect } from 'vitest';
import { render, screen } from '@testing-library/react';
import { TodayClassCard } from '../components/dashboard/TodayClassCard';
import type { TodayClass, SubjectAttendance } from '../types';

/**
 * canBunk logic (Dashboard.tsx):
 *   canBunk = recordedStatus === "present" ||
 *             (recordedStatus === null && subj.safeBunks > 0)
 *
 * This module tests the canBunk formula and the TodayClassCard rendering.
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

function makeClass(
  subjectOverrides: Partial<SubjectAttendance> = {},
  recordedStatus: 'present' | 'absent' | null = null,
): TodayClass {
  const subject = makeSubject(subjectOverrides);
  return {
    id: 'class-1',
    subject,
    time: '10:00',
    endTime: '11:00',
    room: 'Room 301',
    canBunk: recordedStatus === 'present' || (recordedStatus === null && subject.safeBunks > 0),
    recordedStatus,
  };
}

describe('canBunk formula', () => {
  it('18/20 at 85% target → safeBunks=1 → canBunk=true', () => {
    const cls = makeClass({ attended: 18, total: 20, percentage: 90, safeBunks: 1, status: 'borderline' });
    expect(cls.canBunk).toBe(true);
  });

  it('18/21 at 85% target → safeBunks=0 → canBunk=false', () => {
    const cls = makeClass({ attended: 18, total: 21, percentage: 85.7, safeBunks: 0, status: 'borderline' });
    expect(cls.canBunk).toBe(false);
  });

  it('17/21 at 85% target → safeBunks=0 → canBunk=false', () => {
    const cls = makeClass({ attended: 17, total: 21, percentage: 81, safeBunks: 0, status: 'danger' });
    expect(cls.canBunk).toBe(false);
  });

  it('100% with safeBunks=0 → canBunk=false', () => {
    const cls = makeClass({ attended: 1, total: 1, percentage: 100, safeBunks: 0, status: 'safe' });
    expect(cls.canBunk).toBe(false);
  });

  it('0/0 (no data) → safeBunks=0 → canBunk=false', () => {
    const cls = makeClass({ attended: 0, total: 0, percentage: 0, safeBunks: 0, status: 'danger' });
    expect(cls.canBunk).toBe(false);
  });

  it('95/100 at 85% → safeBunks=11 → canBunk=true', () => {
    const cls = makeClass({ attended: 95, total: 100, percentage: 95, safeBunks: 11, status: 'safe' });
    expect(cls.canBunk).toBe(true);
  });

  it('already recorded as present → canBunk=true regardless of safeBunks', () => {
    const cls = makeClass({ attended: 17, total: 21, percentage: 81, safeBunks: 0, status: 'danger' }, 'present');
    expect(cls.canBunk).toBe(true);
  });

  it('already recorded as absent → canBunk=false', () => {
    const cls = makeClass({ attended: 18, total: 20, percentage: 90, safeBunks: 1, status: 'borderline' }, 'absent');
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

  it('shows "Safe to bunk" when recorded as present and safeBunks>0', () => {
    const cls = makeClass({ attended: 18, total: 20, safeBunks: 1 }, 'present');
    renderCard(cls);
    expect(screen.getByText('Safe to bunk')).toBeInTheDocument();
    expect(screen.getByText('1 bunk available')).toBeInTheDocument();
  });

  it('shows "Don\'t bunk" when recorded as absent', () => {
    const cls = makeClass({ attended: 18, total: 21, safeBunks: 0 }, 'absent');
    renderCard(cls);
    expect(screen.getByText("Don't bunk")).toBeInTheDocument();
    expect(screen.getByText('18/21 attended')).toBeInTheDocument();
  });

  it('shows Present/Absent buttons when not recorded', () => {
    const cls = makeClass({ attended: 18, total: 20, safeBunks: 1 });
    renderCard(cls);
    expect(screen.getByText('Present')).toBeInTheDocument();
    expect(screen.getByText('Absent')).toBeInTheDocument();
    expect(screen.queryByText('Safe to bunk')).not.toBeInTheDocument();
    expect(screen.queryByText("Don't bunk")).not.toBeInTheDocument();
  });

  it('shows recorded badge when present', () => {
    const cls = makeClass({ attended: 18, total: 20, safeBunks: 1 }, 'present');
    renderCard(cls);
    expect(screen.getByText('Present')).toBeInTheDocument();
    expect(screen.queryByText('Absent')).not.toBeInTheDocument();
  });

  it('shows recorded badge when absent', () => {
    const cls = makeClass({ attended: 18, total: 20, safeBunks: 1 }, 'absent');
    renderCard(cls);
    expect(screen.getByText('Absent')).toBeInTheDocument();
    expect(screen.queryByText('Present')).not.toBeInTheDocument();
  });

  it('shows "No classes yet" when total is 0', () => {
    const cls = makeClass({ attended: 0, total: 0, safeBunks: 0 });
    renderCard(cls);
    expect(screen.getByText('No classes yet')).toBeInTheDocument();
  });
});
