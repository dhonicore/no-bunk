import { Check, Undo2 } from "lucide-react";
import { cn, formatTime } from "../../lib/utils";
import type { TodayClass } from "../../types";

interface TodayClassCardProps {
  classItem: TodayClass;
  index: number;
  isRecording: boolean;
  onRecord: (subjectId: string, status: "present" | "absent") => void;
  /** True while an undo (DELETE) is in flight for this card. */
  undoing?: boolean;
  /** When provided, a recorded card's verdict becomes tappable to undo.
      Omitted renders the legacy static verdict (backward compatible). */
  onUndo?: (subjectId: string) => void;
}

function getDecisionMessage(classItem: TodayClass): { text: string; color: string } {
  const { canBunk, recordedStatus, bunkReason } = classItem;

  if (recordedStatus === "present") {
    return { text: "Present today", color: "text-safe" };
  }
  if (recordedStatus === "absent") {
    return { text: "Absent today", color: "text-danger" };
  }

  if (canBunk) {
    const reason = bunkReason || "You can still reach your target";
    return { text: reason, color: "text-safe" };
  }

  const reason = bunkReason || "You need to attend this class";
  return { text: reason, color: "text-danger" };
}

export function TodayClassCard({ classItem, index, isRecording, undoing = false, onRecord, onUndo }: TodayClassCardProps) {
  const { subject, time, endTime, canBunk, recordedStatus } = classItem;
  const isRecorded = recordedStatus !== null;
  // Borderline subjects must not look safe while undecided: amber border,
  // badge, and verdict — but only where green would mislead. An unsafe
  // verdict stays red, and recorded cards keep their record state.
  const showBorderline = !isRecorded && canBunk && subject.status === "borderline";
  const decision = getDecisionMessage(classItem);
  const decisionColor = showBorderline ? "text-warn" : decision.color;

  return (
    <div
      className={cn(
        "animate-in",
        index === 1 && "animate-in-delay-1",
        index === 2 && "animate-in-delay-2",
        index === 3 && "animate-in-delay-3"
      )}
    >
      <div className={cn(showBorderline ? "nb-card-warn" : canBunk ? "nb-card-safe" : "nb-card-danger", "transition-colors duration-200")}>
        <div className="px-5 py-4">
          {/* Top: Subject + Time */}
          <div className="flex items-start justify-between gap-3 mb-3">
            <div className="min-w-0 flex-1">
              <h3 className="text-[16px] font-semibold tracking-[-0.01em] text-ink leading-tight truncate">
                {subject.name}
              </h3>
              <div className="text-[12px] text-ink-faint mt-0.5 tabular-nums">
                {formatTime(time)} — {formatTime(endTime)}
              </div>
            </div>
            {showBorderline && (
              <span className="nb-badge nb-badge-warn flex-shrink-0 mt-0.5">
                Borderline
              </span>
            )}
          </div>

          {/* Decision message — the focal point. While saving, the tapped
              choice shows neutrally marked as unconfirmed; only a
              successful save earns the colored checkmark. A recorded
              verdict is tappable to undo it (same styling, plus an
              undo glyph and an explicit label). */}
          {isRecording ? (
            <div role="status" className="text-[14px] font-semibold mb-3 flex items-center gap-1.5 text-ink-faint">
              <span className="h-1.5 w-1.5 rounded-full bg-ink-muted animate-pulse flex-shrink-0" />
              {undoing ? "Undoing…" : `${decision.text} · Saving…`}
            </div>
          ) : isRecorded && onUndo ? (
            <button
              type="button"
              onClick={() => onUndo(subject.id)}
              aria-label={`Undo ${recordedStatus} marking for ${subject.name}`}
              className={cn("nb-pressable nb-focusable text-[14px] font-semibold mb-3 flex items-center gap-1.5", decisionColor)}
            >
              <Check size={15} strokeWidth={2.5} aria-hidden="true" />
              {decision.text}
              <Undo2 size={14} className="opacity-70" aria-hidden="true" />
            </button>
          ) : (
            <div className={cn("text-[14px] font-semibold mb-3 flex items-center gap-1.5", decisionColor)}>
              {isRecorded && <Check size={15} strokeWidth={2.5} aria-hidden="true" />}
              {decision.text}
            </div>
          )}

          {/* Bottom: Numbers + Action. Buttons stack full-width below the
              sm breakpoint: side-by-side overflows 320px viewports, and
              full-width targets are easier to hit with a thumb. */}
          <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
            <div className="flex items-baseline gap-2">
              <span className="text-[22px] font-bold tracking-[-0.02em] text-ink tabular-nums">
                {subject.percentage}
                <span className="text-[14px] text-ink-muted">%</span>
              </span>
              <span className="text-[12px] text-ink-faint tabular-nums">
                {subject.attended}/{subject.total}
              </span>
            </div>

            {/* While saving, the buttons stay in place (disabled) so the
                layout never shifts and no stale bunk count is shown as
                current; the decision line above carries the pending state. */}
            {!isRecorded || isRecording ? (
              <div className="grid grid-cols-2 gap-2 sm:flex sm:items-center">
                <button
                  onClick={() => onRecord(subject.id, "present")}
                  disabled={isRecording}
                  className="nb-pressable nb-focusable min-w-20 px-4 py-2.5 sm:py-2 text-center text-[13px] font-semibold rounded-lg bg-safe/15 text-safe hover:bg-safe/25 disabled:opacity-40 disabled:pointer-events-none"
                >
                  {isRecording ? "..." : "Present"}
                </button>
                <button
                  onClick={() => onRecord(subject.id, "absent")}
                  disabled={isRecording}
                  className="nb-pressable nb-focusable min-w-20 px-4 py-2.5 sm:py-2 text-center text-[13px] font-semibold rounded-lg bg-danger/12 text-danger hover:bg-danger/20 disabled:opacity-40 disabled:pointer-events-none"
                >
                  {isRecording ? "..." : "Absent"}
                </button>
              </div>
            ) : (
              <span className="text-[12px] text-ink-faint font-medium">
                {subject.safeBunks > 0
                  ? `${subject.safeBunks} bunk${subject.safeBunks !== 1 ? "s" : ""} left`
                  : `${subject.attended}/${subject.total}`}
              </span>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}
