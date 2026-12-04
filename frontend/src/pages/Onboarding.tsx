import { useState, useCallback, useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { Check } from "lucide-react";
import { useAuth } from "../lib/auth";
import {
  fetchScheduledCounts,
  patchUser,
  setBaselines,
  setCohort,
} from "../lib/api";
import type { ScheduledSubject } from "../types";

type Step = 1 | 2 | 3;

interface Profile {
  name: string;
  section: string;
  batch: string;
  attendanceTarget: number;
}

interface BaselineSubject {
  subject_id: string;
  name: string;
  is_lab: boolean;
  scheduled_count: number;
  present: string;
}

interface OnboardingState {
  profile: Profile;
  baseline: BaselineSubject[];
  step: Step;
  loading: boolean;
  error: string | null;
  submitting: boolean;
}

function pctLabel(present: string, scheduled: number): string {
  if (scheduled === 0) return "";
  const p = parseInt(present, 10);
  if (Number.isNaN(p)) return "";
  return `${((p / scheduled) * 100).toFixed(1)}%`;
}

function overallPct(baseline: BaselineSubject[]): string {
  let present = 0;
  let total = 0;
  for (const s of baseline) {
    const p = parseInt(s.present, 10);
    if (!Number.isNaN(p)) present += p;
    total += s.scheduled_count;
  }
  if (total === 0) return "—";
  return `${((present / total) * 100).toFixed(1)}%`;
}

function completedCount(baseline: BaselineSubject[]): number {
  return baseline.filter((s) => {
    if (s.scheduled_count === 0) return true;
    return s.present !== "";
  }).length;
}

function validateBaseline(baseline: BaselineSubject[]): string | null {
  for (const s of baseline) {
    if (s.scheduled_count === 0) continue;
    const p = parseInt(s.present, 10);
    if (s.present === "") return `${s.name}: Enter how many classes you attended.`;
    if (Number.isNaN(p) || p < 0) return `${s.name}: Present can't be negative.`;
    if (p > s.scheduled_count) {
      return `${s.name}: Can't exceed ${s.scheduled_count} scheduled.`;
    }
  }
  return null;
}

/**
 * Ordering is security-relevant: a failed baseline save must NOT leave the
 * user flagged as onboarded, or they can never return to retry it.
 * Exported for a direct regression test of the call order.
 */
export async function completeOnboardingFlow(
  actions: {
    patchUser: (data: {
      name: string; section: string; batch: string;
      attendance_target: number; onboarded: boolean;
    }) => Promise<void>;
    setBaselines: (rows: Array<{ subject_id: string; conducted: number; present: number }>) => Promise<void>;
    refreshProfile: () => Promise<void>;
    completeOnboarding: () => void;
  },
  profile: Profile,
  baseline: BaselineSubject[],
): Promise<void> {
  const toSave = baseline
    .filter((s) => s.scheduled_count > 0)
    .map((s) => ({
      subject_id: s.subject_id,
      conducted: s.scheduled_count,
      present: parseInt(s.present, 10) || 0,
    }));

  if (toSave.length > 0) await actions.setBaselines(toSave);
  await actions.patchUser({
    name: profile.name,
    section: profile.section,
    batch: profile.batch,
    attendance_target: profile.attendanceTarget,
    onboarded: true,
  });
  await actions.refreshProfile();
  actions.completeOnboarding();
}

const INITIAL: OnboardingState = {
  profile: { name: "", section: "A", batch: "A2", attendanceTarget: 85 },
  baseline: [],
  step: 1,
  loading: false,
  error: null,
  submitting: false,
};

export function Onboarding() {
  const { completeOnboarding, refreshProfile } = useAuth();
  const navigate = useNavigate();
  const [state, setState] = useState<OnboardingState>(INITIAL);
  const { profile, baseline, step, loading, error, submitting } = state;

  const updateProfile = useCallback(
    (field: keyof Profile, value: string | number) =>
      setState((s) => ({ ...s, profile: { ...s.profile, [field]: value } })),
    []
  );

  const updatePresent = useCallback(
    (index: number, value: string) =>
      setState((s) => {
        const next = [...s.baseline];
        next[index] = { ...next[index], present: value };
        return { ...s, baseline: next };
      }),
    []
  );

  const setStep = useCallback(
    (next: Step) => setState((s) => ({ ...s, step: next })),
    []
  );

  // Persist the chosen cohort FIRST: scheduled-counts and the baseline POST
  // both read the stored section/batch, so they must already agree here.
  const continueFromProfile = useCallback(async () => {
    if (state.loading) return;
    setState((s) => ({ ...s, loading: true, error: null }));
    try {
      await setCohort(profile.section, profile.batch);
      setState((s) => ({ ...s, loading: false, step: 2 }));
    } catch (err) {
      setState((s) => ({
        ...s,
        loading: false,
        error: err instanceof Error ? err.message : "Failed to save section/batch",
      }));
    }
  }, [state.loading, profile.section, profile.batch]);

  useEffect(() => {
    if (step !== 2 || baseline.length > 0) return;

    let cancelled = false;

    (async () => {
      setState((s) => ({ ...s, loading: true, error: null }));
      try {
        const data = await fetchScheduledCounts();
        if (cancelled) return;
        const bl: BaselineSubject[] = (data.subjects ?? []).map(
          (s: ScheduledSubject) => ({
            subject_id: s.subject_id,
            name: s.name,
            is_lab: s.is_lab,
            scheduled_count: s.scheduled_count,
            present: "",
          })
        );
        setState((s) => ({ ...s, baseline: bl, loading: false }));
      } catch (err) {
        if (cancelled) return;
        setState((s) => ({
          ...s,
          loading: false,
          error: err instanceof Error ? err.message : "Failed to load schedule",
        }));
      }
    })();

    return () => { cancelled = true; };
  }, [step, baseline.length, profile.section, profile.batch]);

  const finish = useCallback(async () => {
    const err = validateBaseline(baseline);
    if (err) return;

    setState((s) => ({ ...s, submitting: true }));
    try {
      await completeOnboardingFlow(
        { patchUser, setBaselines, refreshProfile, completeOnboarding },
        profile,
        baseline,
      );
      navigate("/dashboard", { replace: true });
    } catch (err) {
      setState((s) => ({
        ...s,
        submitting: false,
        error: err instanceof Error ? err.message : "Failed to save. Try again.",
      }));
    }
  }, [baseline, profile, completeOnboarding, refreshProfile, navigate]);

  const progress = (step / 3) * 100;

  return (
    <div className="min-h-dvh bg-bg flex flex-col">
      <div className="px-4 pt-4 pb-3 flex items-center justify-between">
        <span className="font-display text-[15px] font-semibold tracking-[-0.02em] text-ink">
          NoBunk
        </span>
        <span className="text-[12px] font-medium text-ink-muted tabular-nums">
          Step {step} of 3
        </span>
      </div>

      <div
        className="h-1 bg-surface-elevated"
        role="progressbar"
        aria-label="Onboarding progress"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(progress)}
      >
        <div
          className="h-full rounded-r-full bg-accent transition-[width] duration-250 ease-out"
          style={{ width: `${progress}%` }}
        />
      </div>

      <div className="flex-1 flex flex-col overflow-hidden">
        {step === 1 && (
          <ProfileStep
            profile={profile}
            onChange={updateProfile}
            onContinue={continueFromProfile}
            loading={loading}
            error={error}
          />
        )}
        {step === 2 && (
          <AttendanceStep
            baseline={baseline}
            loading={loading}
            error={error}
            onChange={updatePresent}
            onBack={() => setStep(1)}
            onContinue={() => setStep(3)}
          />
        )}
        {step === 3 && (
          <ReadyStep
            baseline={baseline}
            target={profile.attendanceTarget}
            submitting={submitting}
            error={error}
            onBack={() => setStep(2)}
            onFinish={finish}
          />
        )}
      </div>
    </div>
  );
}

function ProfileStep({
  profile,
  onChange,
  onContinue,
  loading,
  error,
}: {
  profile: Profile;
  onChange: (field: keyof Profile, value: string | number) => void;
  onContinue: () => void;
  loading: boolean;
  error: string | null;
}) {
  return (
    <div className="flex-1 flex flex-col px-4 sm:px-8 py-7 max-w-lg mx-auto w-full animate-in">
      <h1 className="font-display text-[29px] sm:text-[32px] font-semibold tracking-[-0.03em] text-ink mb-1.5">
        Set up your profile
      </h1>
      <p className="text-[14px] text-ink-muted leading-relaxed mb-7">
        A few details so your timetable and targets are right.
      </p>

      <div className="flex flex-col gap-4">
        <div>
          <label
            htmlFor="ob-name"
            className="block text-[11px] font-semibold text-ink-muted uppercase tracking-[0.08em] mb-1.5"
          >
            Name
          </label>
          <input
            id="ob-name"
            type="text"
            autoComplete="name"
            value={profile.name}
            onChange={(e) => onChange("name", e.target.value)}
            className="nb-input"
            placeholder="Your name"
          />
        </div>

        <div className="grid grid-cols-2 gap-3">
          <div>
            <label
              htmlFor="ob-section"
              className="block text-[11px] font-semibold text-ink-muted uppercase tracking-[0.08em] mb-1.5"
            >
              Section
            </label>
            <select
              id="ob-section"
              value={profile.section}
              onChange={(e) => onChange("section", e.target.value)}
              className="nb-input"
            >
              <option>A</option>
            </select>
          </div>
          <div>
            <label
              htmlFor="ob-batch"
              className="block text-[11px] font-semibold text-ink-muted uppercase tracking-[0.08em] mb-1.5"
            >
              Batch
            </label>
            <select
              id="ob-batch"
              value={profile.batch}
              onChange={(e) => onChange("batch", e.target.value)}
              className="nb-input"
            >
              <option>A1</option>
              <option>A2</option>
              <option>A3</option>
            </select>
          </div>
        </div>

        <div>
          <label className="block text-[11px] font-semibold text-ink-muted uppercase tracking-[0.08em] mb-1.5">
            Attendance goal
          </label>
          <div className="grid grid-cols-3 gap-2">
            {[75, 80, 85].map((t) => (
              <button
                key={t}
                type="button"
                onClick={() => onChange("attendanceTarget", t)}
                aria-pressed={profile.attendanceTarget === t}
                className={
                  profile.attendanceTarget === t
                    ? "nb-pressable nb-focusable min-h-11 rounded-xl border border-accent bg-accent px-2 text-[13px] font-semibold text-accent-ink tabular-nums"
                    : "nb-pressable nb-focusable min-h-11 rounded-xl border border-border bg-transparent px-2 text-[13px] font-semibold text-ink-muted hover:border-ink-faint hover:text-ink tabular-nums"
                }
              >
                {t}%
              </button>
            ))}
          </div>
          <p className="text-[12px] text-ink-faint mt-2">
            This is your planning goal. The phase requirement still applies.
          </p>
        </div>
      </div>

      {error && (
        <p role="alert" className="text-[13px] font-semibold text-danger mt-4">{error}</p>
      )}
      <div className="mt-auto pt-8">
        <button
          onClick={onContinue}
          disabled={loading}
          className="nb-btn nb-focusable nb-btn-primary w-full text-[14px] font-bold disabled:opacity-40 disabled:pointer-events-none"
        >
          {loading ? "Saving…" : "Continue"}
        </button>
      </div>
    </div>
  );
}

function AttendanceStep({
  baseline,
  loading,
  error,
  onChange,
  onBack,
  onContinue,
}: {
  baseline: BaselineSubject[];
  loading: boolean;
  error: string | null;
  onChange: (index: number, value: string) => void;
  onBack: () => void;
  onContinue: () => void;
}) {
  const validationError = validateBaseline(baseline);
  const done = completedCount(baseline);
  const total = baseline.length;
  const canContinue = !validationError && done === total && total > 0;
  // Only show a headline percentage once every subject is entered. A
  // partial sum would silently count blank fields as zero and understate
  // the student's real attendance.
  const summary = canContinue ? overallPct(baseline) : "—";

  return (
    <div className="flex-1 flex flex-col overflow-hidden animate-in">
      <div className="px-4 sm:px-8 pt-6 pb-4">
        <h1 className="font-display text-[29px] sm:text-[32px] font-semibold tracking-[-0.03em] text-ink mb-1.5">
          Attendance so far
        </h1>
        <p className="text-[14px] text-ink-muted leading-relaxed mb-5">
          Enter how many classes you&apos;ve attended in each subject. We&apos;ll calculate the rest.
        </p>

        <div className="nb-card-static px-4 py-3">
          <div className="flex items-center justify-between gap-3">
            <div>
              <div className="text-[10px] font-semibold text-ink-faint uppercase tracking-[0.08em]">
                Overall
              </div>
              <div className="mt-0.5 font-display text-[24px] font-semibold tracking-[-0.02em] text-ink tabular-nums">
                {summary}
              </div>
            </div>
            <div className="text-right">
              <div className="text-[12px] font-medium text-ink-muted tabular-nums">
                {done} / {total}
              </div>
              <div className="text-[11px] text-ink-faint">subjects entered</div>
            </div>
          </div>
          <div
            className="nb-progress mt-3"
            role="progressbar"
            aria-label="Subjects entered"
            aria-valuemin={0}
            aria-valuemax={total || 1}
            aria-valuenow={done}
          >
            <div
              className="nb-progress-fill"
              style={{ width: `${total > 0 ? (done / total) * 100 : 0}%` }}
            />
          </div>
        </div>

        {(error || validationError) && (
          <div className="mt-3 rounded-xl bg-danger-dim px-4 py-2.5">
            <p className="text-[12px] font-semibold text-danger">
              {error || validationError}
            </p>
          </div>
        )}
      </div>

      <div className="flex-1 overflow-y-auto px-4 sm:px-8 pb-4">
        <div className="max-w-lg mx-auto w-full">
          {loading ? (
            <div className="nb-card-static px-5 py-12 text-center">
              <p className="text-[14px] font-medium text-ink-faint animate-pulse">
                Calculating your schedule…
              </p>
            </div>
          ) : (
            <div className="flex flex-col gap-2">
              {baseline.map((s, i) => {
                const pct = pctLabel(s.present, s.scheduled_count);
                const noClasses = s.scheduled_count === 0;
                const filled = s.present !== "";
                const over = filled && parseInt(s.present, 10) > s.scheduled_count;

                return (
                  <div key={s.subject_id} className="nb-card-static px-4 py-3">
                    <div className="flex items-start justify-between gap-3">
                      <div className="min-w-0 flex-1">
                        <div className="flex items-baseline gap-2">
                          <span className="text-[14px] font-semibold text-ink leading-snug">
                            {s.name}
                          </span>
                          {s.is_lab && (
                            <span className="text-[10px] font-medium text-ink-faint">Lab</span>
                          )}
                        </div>
                        <p className="text-[12px] text-ink-faint mt-0.5">
                          {noClasses
                            ? "No classes scheduled yet"
                            : `${s.scheduled_count} class${s.scheduled_count !== 1 ? "es" : ""} scheduled`}
                        </p>
                      </div>
                      {filled && !noClasses && (
                        <span
                          className={`text-[13px] font-semibold tabular-nums ${
                            over ? "text-danger" : "text-ink-muted"
                          }`}
                        >
                          {pct}
                        </span>
                      )}
                    </div>

                    {!noClasses && (
                      <div className="mt-3 flex items-center gap-2">
                        <label
                          htmlFor={`ob-present-${s.subject_id}`}
                          className="text-[12px] font-medium text-ink-muted"
                        >
                          Attended
                        </label>
                        <input
                          id={`ob-present-${s.subject_id}`}
                          type="number"
                          inputMode="numeric"
                          min={0}
                          max={s.scheduled_count}
                          value={s.present}
                          onFocus={(e) => e.currentTarget.select()}
                          onChange={(e) => {
                            const v = e.target.value;
                            if (v === "" || (!v.includes("-") && Number(v) >= 0)) {
                              onChange(i, v);
                            }
                          }}
                          className="nb-input w-20 px-2 text-center font-semibold tabular-nums"
                          placeholder="0"
                          aria-label={`${s.name} present classes`}
                        />
                        <span className="text-[12px] text-ink-faint tabular-nums">
                          of {s.scheduled_count}
                        </span>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>

      <div className="border-t border-border bg-surface px-4 sm:px-8 py-3">
        <div className="max-w-lg mx-auto w-full flex gap-2">
          <button
            onClick={onBack}
            className="nb-btn nb-focusable nb-btn-secondary flex-1 text-[13px]"
          >
            Back
          </button>
          <button
            onClick={onContinue}
            disabled={!canContinue}
            className="nb-btn nb-focusable nb-btn-primary flex-[1.4] text-[14px] font-bold disabled:opacity-40 disabled:pointer-events-none"
          >
            Continue
          </button>
        </div>
      </div>
    </div>
  );
}

function ReadyStep({
  baseline,
  target,
  submitting,
  error,
  onBack,
  onFinish,
}: {
  baseline: BaselineSubject[];
  target: number;
  submitting: boolean;
  error: string | null;
  onBack: () => void;
  onFinish: () => void;
}) {
  const summary = overallPct(baseline);
  const totalScheduled = baseline.reduce((a, s) => a + s.scheduled_count, 0);
  const totalPresent = baseline.reduce(
    (a, s) => a + (parseInt(s.present, 10) || 0),
    0
  );

  return (
    <div className="flex-1 flex flex-col px-4 sm:px-8 py-7 max-w-lg mx-auto w-full animate-in">
      <div className="grid h-10 w-10 place-items-center rounded-full bg-accent-dim text-accent mb-5">
        <Check size={20} strokeWidth={2.5} aria-hidden="true" />
      </div>
      <h1 className="font-display text-[29px] sm:text-[32px] font-semibold tracking-[-0.03em] text-ink mb-1.5">
        You&apos;re ready.
      </h1>
      <p className="text-[14px] text-ink-muted leading-relaxed mb-7">
        Check your baseline before we start. You can correct any day later in History.
      </p>

      <div className="nb-card-static nb-divide overflow-hidden mb-5">
        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <span className="text-[12px] font-medium text-ink-muted">Baseline attendance</span>
          <span className="font-display text-[22px] font-semibold tracking-[-0.02em] text-ink tabular-nums">
            {summary}
          </span>
        </div>
        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <span className="text-[12px] font-medium text-ink-muted">Classes recorded</span>
          <span className="text-[15px] font-semibold text-ink tabular-nums">
            {totalPresent} / {totalScheduled}
          </span>
        </div>
        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <span className="text-[12px] font-medium text-ink-muted">Planning goal</span>
          <span className="text-[15px] font-semibold text-ink tabular-nums">
            {target}%
          </span>
        </div>
      </div>

      {error && (
        <div className="mb-4 rounded-xl bg-danger-dim px-4 py-2.5">
          <p className="text-[12px] font-semibold text-danger">{error}</p>
        </div>
      )}

      <div className="mt-auto flex gap-2 pt-6">
        <button
          onClick={onBack}
          disabled={submitting}
          className="nb-btn nb-focusable nb-btn-secondary flex-1 text-[13px] disabled:opacity-40"
        >
          Back
        </button>
        <button
          onClick={onFinish}
          disabled={submitting}
          className="nb-btn nb-focusable nb-btn-primary flex-[1.4] text-[14px] font-bold disabled:opacity-40 disabled:pointer-events-none"
        >
          {submitting ? "Saving…" : "Get started"}
        </button>
      </div>
    </div>
  );
}
