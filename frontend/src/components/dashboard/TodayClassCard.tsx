import { Check, Undo2, X } from "lucide-react";
import { cn, formatTime } from "../../lib/utils";
import { formatPct, useAnimatedNumber } from "../../lib/useAnimatedNumber";
import type { VerdictTone } from "../../lib/verdict";
import type { TodayClass } from "../../types";

interface TodayClassCardProps {
  classItem: TodayClass;
  index: number;
  isRecording: boolean;
  onRecord: (subjectId: string, status: "present" | "absent") => void;
  /** True while an undo (DELETE) is in flight for this card. */
  undoing?: boolean;
  /** True while the displayed forecast belongs to a previous goal. */
  stale?: boolean;
  /** When provided, a recorded card's verdict becomes tappable to undo.
      Omitted renders the legacy static verdict (backward compatible). */
  onUndo?: (subjectId: string) => void;
}

interface Verdict {
  label: string;
  tone: VerdictTone;
  explanation: string;
}

function verdictFor(
  classItem: TodayClass,
  afterSkip: string,
  stale: boolean,
): Verdict {
  const { canBunk, bunkReason, forecast, subject, belowTarget } = classItem;
  const target = formatPct(subject.target);
  const hasData = (forecast?.has_data ?? false) || subject.total > 0;

  if (stale) {
    return {
      label: "Updating",
      tone: "muted",
      explanation: "Checking this class against your new goal.",
    };
  }

  if (!hasData) {
    return {
      label: "Attend",
      tone: "muted",
      explanation: "No attendance recorded yet. Mark this class to start tracking.",
    };
  }

  // The exact backend flag is required before claiming a class is safe to
  // miss. An older backend may omit it; never infer safety from a missing
  // or null value.
  const belowKnown =
    typeof belowTarget === "boolean" ||
    typeof forecast?.below_target === "boolean";
  if (!belowKnown) {
    return {
      label: "Attend",
      tone: "muted",
      explanation: "Attendance status is updating. Check again before skipping.",
    };
  }
  const recovering =
    typeof belowTarget === "boolean"
      ? belowTarget
      : forecast!.below_target === true;

  if (recovering) {
    if (forecast && !forecast.attainable) {
      return {
        label: "Recovering",
        tone: "warn",
        explanation: `The ${target}% goal is out of reach this semester — attending still protects your final percentage.`,
      };
    }
    if (forecast && forecast.required_remaining_attendance > 0) {
      return {
        label: "Recovering",
        tone: "warn",
        explanation: `Attend ${forecast.required_remaining_attendance} of ${forecast.remaining_classes} remaining classes to get back to ${target}%.`,
      };
    }
    return {
      label: "Recovering",
      tone: "warn",
      explanation: `Below your ${target}% goal — attend to start recovering.`,
    };
  }

  if (canBunk) {
    return {
      label: "Safe to miss",
      tone: "safe",
      explanation: `Still ${afterSkip}% after this class — above your ${target}% goal.`,
    };
  }

  return {
    label: "Attend",
    tone: "danger",
    explanation:
      bunkReason || `Missing this class drops you below your ${target}% goal.`,
  };
}

const toneText: Record<VerdictTone, string> = {
  safe: "text-safe",
  warn: "text-warn",
  danger: "text-danger",
  muted: "text-ink-muted",
};

const toneDot: Record<VerdictTone, string> = {
  safe: "bg-safe",
  warn: "bg-warn",
  danger: "bg-danger",
  muted: "bg-ink-faint",
};

const toneCard: Record<VerdictTone, string> = {
  safe: "nb-card-safe",
  warn: "nb-card-warn",
  danger: "nb-card-danger",
  muted: "nb-card-static",
};

export function TodayClassCard({ classItem, index, isRecording, undoing = false, stale = false, onRecord, onUndo }: TodayClassCardProps) {
  const { subject, time, endTime, room, recordedStatus } = classItem;
  // The explanation must be stable: animate the big number, not the sentence.
  const afterSkip = formatPct(classItem.afterSkipPercentage);
  const current = formatPct(useAnimatedNumber(subject.percentage));
  const verdict = verdictFor(classItem, afterSkip, stale);
  const hasData = (classItem.forecast?.has_data ?? false) || subject.total > 0;
  const isRecorded = recordedStatus !== null;

  // Recorded classes collapse into a single compact row. The change is
  // immediate on tap, while the request is still in flight; failure expands
  // the full card again with the error surfaced by Dashboard.
  if (isRecorded) {
    const present = recordedStatus === "present";
    return (
      <div className="nb-row-enter">
        <div className="nb-card-static px-4 py-3 flex items-center gap-3">
          <span
            aria-hidden="true"
            className={cn(
              "grid h-9 w-9 flex-shrink-0 place-items-center rounded-full",
              present ? "bg-safe-dim text-safe" : "bg-danger-dim text-danger",
            )}
          >
            {present ? <Check size={16} strokeWidth={2.5} /> : <X size={16} strokeWidth={2.5} />}
          </span>
          <div className="min-w-0 flex-1">
            <p className="text-[14px] font-semibold text-ink leading-tight truncate">
              {subject.name}
            </p>
            <p className="text-[12px] text-ink-faint tabular-nums mt-0.5 truncate">
              {formatTime(time)} – {formatTime(endTime)}
              {room ? ` · ${room}` : ""}
              <span className="text-ink-faint"> · </span>
              <span className={present ? "text-safe" : "text-danger"}>
                {present ? "Present" : "Absent"}
              </span>
              {isRecording && (
                <>
                  <span className="text-ink-faint"> · </span>
                  <span role="status" className="text-ink-faint">
                    Saving…
                  </span>
                </>
              )}
            </p>
          </div>
          {onUndo && (
            <button
              type="button"
              onClick={() => onUndo(subject.id)}
              disabled={isRecording}
              aria-label={`Undo ${recordedStatus} marking for ${subject.name}`}
              className="nb-pressable nb-focusable flex min-h-11 min-w-11 flex-shrink-0 items-center justify-center gap-1.5 rounded-xl px-2 text-[12px] font-semibold text-ink-muted hover:bg-surface-elevated hover:text-ink disabled:opacity-40"
            >
              <Undo2 size={15} aria-hidden="true" />
              Undo
            </button>
          )}
        </div>
      </div>
    );
  }

  return (
    <div
      className={cn(
        "animate-in",
        index === 1 && "animate-in-delay-1",
        index === 2 && "animate-in-delay-2",
        index === 3 && "animate-in-delay-3",
      )}
    >
      <article className={cn(toneCard[verdict.tone], "transition-colors duration-200")}>
        <div className="px-4 py-4">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              <h3 className="text-[16px] font-semibold tracking-[-0.01em] text-ink leading-tight truncate">
                {subject.name}
              </h3>
              <p className="text-[12px] text-ink-faint mt-1 tabular-nums truncate">
                {formatTime(time)} – {formatTime(endTime)}
                {room ? ` · ${room}` : ""}
              </p>
            </div>
            <span
              className={cn(
                "flex flex-shrink-0 items-center gap-1.5 pt-0.5 text-[11px] font-semibold uppercase tracking-[0.08em]",
                toneText[verdict.tone],
              )}
            >
              <span aria-hidden="true" className={cn("h-1.5 w-1.5 rounded-full", toneDot[verdict.tone])} />
              {verdict.label}
            </span>
          </div>

          <p className={cn("mt-3 text-[13px] font-medium leading-snug", toneText[verdict.tone])}>
            {verdict.explanation}
          </p>

          <div className="mt-4">
            <div className="mb-2 flex items-end justify-between gap-3">
              <div className="flex items-baseline gap-1.5">
                <span className="font-display text-[24px] font-semibold tracking-[-0.02em] text-ink tabular-nums leading-none">
                  {hasData ? current : "—"}
                  {hasData && <span className="text-[14px] text-ink-muted">%</span>}
                </span>
                <span className="text-[11px] text-ink-faint tabular-nums">
                  {hasData ? `${subject.attended}/${subject.total} attended` : "No classes recorded"}
                </span>
              </div>
              <span className="text-[11px] text-ink-faint tabular-nums flex-shrink-0">
                Goal {formatPct(subject.target)}%
              </span>
            </div>
            <div
              className="nb-progress"
              role="progressbar"
              aria-label={`Current attendance in ${subject.name}`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={hasData ? Math.round(subject.percentage) : undefined}
            >
              <div
                className="nb-progress-fill"
                style={{ width: `${hasData ? Math.min(100, Math.max(0, subject.percentage)) : 0}%` }}
              />
              {subject.target > 0 && subject.target <= 100 && (
                <span
                  aria-hidden="true"
                  className="nb-progress-marker"
                  style={{ left: `${subject.target}%` }}
                />
              )}
            </div>
          </div>

          {undoing && (
            <p role="status" className="mt-3 flex items-center gap-1.5 text-[12px] font-medium text-ink-faint">
              <span className="h-1.5 w-1.5 rounded-full bg-ink-muted animate-pulse" />
              Undoing…
            </p>
          )}

          <div className="mt-4 grid grid-cols-2 gap-2">
            <button
              type="button"
              onClick={() => onRecord(subject.id, "present")}
              disabled={isRecording}
              className="nb-pressable nb-focusable min-h-11 rounded-xl border border-safe/25 bg-safe-dim px-4 text-[13px] font-semibold text-safe hover:bg-safe/20 disabled:opacity-40 disabled:pointer-events-none"
            >
              Present
            </button>
            <button
              type="button"
              onClick={() => onRecord(subject.id, "absent")}
              disabled={isRecording}
              className="nb-pressable nb-focusable min-h-11 rounded-xl border border-danger/25 bg-danger-dim px-4 text-[13px] font-semibold text-danger hover:bg-danger/20 disabled:opacity-40 disabled:pointer-events-none"
            >
              Absent
            </button>
          </div>
        </div>
      </article>
    </div>
  );
}
