import { describe, it, expect, vi } from 'vitest';
import { completeOnboardingFlow } from '../pages/Onboarding';

type BaselineRow = { subject_id: string; conducted: number; present: number };
type ProfileData = {
  name: string; section: string; batch: string; attendance_target: number; onboarded: boolean;
};

type Actions = {
  setBaselines: (rows: BaselineRow[]) => Promise<void>;
  patchUser: (data: ProfileData) => Promise<void>;
  refreshProfile: () => Promise<void>;
  completeOnboarding: () => void;
};

const profile = {
  name: 'Student', section: 'A', batch: 'A2', attendanceTarget: 85,
};

const baseline = [
  { subject_id: 'math', name: 'Math', is_lab: false, scheduled_count: 10, present: '8' },
  { subject_id: 'lab', name: 'Lab', is_lab: true, scheduled_count: 0, present: '' },
];

function actions(overrides: Partial<Actions> = {}): Actions {
  return {
    setBaselines: overrides.setBaselines ?? vi.fn(async () => {}),
    patchUser: overrides.patchUser ?? vi.fn(async () => {}),
    refreshProfile: overrides.refreshProfile ?? vi.fn(async () => {}),
    completeOnboarding: overrides.completeOnboarding ?? vi.fn(() => {}),
  };
}

describe('onboarding completion ordering', () => {
  it('saves baselines before marking the user onboarded', async () => {
    const calls: string[] = [];
    const a = actions({
      setBaselines: vi.fn(async () => { calls.push('baselines'); }),
      patchUser: vi.fn(async () => { calls.push('onboarded'); }),
      refreshProfile: vi.fn(async () => { calls.push('refresh'); }),
      completeOnboarding: vi.fn(() => { calls.push('complete'); }),
    });

    await completeOnboardingFlow(a, profile, baseline);

    expect(calls).toEqual(['baselines', 'onboarded', 'refresh', 'complete']);
    expect(a.setBaselines).toHaveBeenCalledWith([
      { subject_id: 'math', conducted: 10, present: 8 },
    ]);
    expect(a.patchUser).toHaveBeenCalledWith(expect.objectContaining({ onboarded: true }));
  });

  it('does not mark onboarded when the baseline save fails', async () => {
    const a = actions({
      setBaselines: vi.fn(async () => { throw new Error('DB down'); }),
    });

    await expect(completeOnboardingFlow(a, profile, baseline)).rejects.toThrow('DB down');
    expect(a.patchUser).not.toHaveBeenCalled();
    expect(a.refreshProfile).not.toHaveBeenCalled();
    expect(a.completeOnboarding).not.toHaveBeenCalled();
  });
});
