import { cn } from "../../lib/utils";
import type { TodayClass } from "../../types";

interface TodayClassCardProps {
  classItem: TodayClass;
  index: number;
  isRecording: boolean;
  onRecord: (subjectId: string, status: "present" | "absent") => void;
}

export function TodayClassCard({ classItem, index, isRecording, onRecord }: TodayClassCardProps) {
  const { subject, time, endTime, room, canBunk, recordedStatus, afterSkipPercentage, bunkReason } = classItem;
  const isZero = subject.total === 0;
  const isRecorded = recordedStatus !== null;

  return (
    <div
      className={cn(
        "animate-in",
        index === 1 && "animate-in-delay-1",
        index === 2 && "animate-in-delay-2",
        index === 3 && "animate-in-delay-3"
      )}
    >
      <div className={cn(canBunk ? "nb-card-safe" : "nb-card-danger")}>
        {/* Top: Subject + Time */}
        <div className="px-5 pt-4 pb-3">
          <div className="flex items-start justify-between gap-3">
            <div className="min-w-0 flex-1">
              <h3 className="font-display text-[17px] font-bold tracking-[-0.01em] text-ink leading-tight truncate">
                {subject.name}
              </h3>
              <div className="font-body text-[13px] text-ink-muted mt-1">
                {time} — {endTime}
                {room && (
                  <span className="text-ink-faint"> · {room}</span>
                )}
              </div>
            </div>
            {isRecorded && (
              <div
                className={cn(
                  "nb-badge flex-shrink-0 mt-0.5",
                  recordedStatus === "present" ? "nb-badge-safe" : "nb-badge-danger"
                )}
              >
                {recordedStatus === "present" ? "Present" : "Absent"}
              </div>
            )}
          </div>
        </div>

        {/* Middle: The Numbers */}
        <div className="px-5 pb-3">
          {isZero ? (
            <div className="flex items-baseline gap-3">
              <span className="font-display text-[20px] font-bold text-ink-faint">
                No classes yet
              </span>
            </div>
          ) : (
            <div className="flex items-baseline gap-3">
              <span className="font-display text-[44px] font-bold tracking-[-0.04em] leading-none text-ink">
                {subject.percentage}
                <span className="text-[28px]">%</span>
              </span>
              <span className="font-display text-[13px] font-medium text-ink-muted">
                Target {subject.target}%
              </span>
            </div>
          )}
        </div>

        {/* Bottom: Answer + Action */}
        <div
          className={cn(
            "px-5 py-3 border-t-2",
            canBunk
              ? "border-safe/30 bg-safe/[0.04]"
              : "border-danger/30 bg-danger/[0.04]"
          )}
        >
          {!isRecorded && (
            <div
              className={cn(
                "font-display text-[13px] font-bold uppercase tracking-[0.06em] mb-1",
                canBunk ? "text-safe" : "text-danger"
              )}
            >
              {canBunk ? "Safe to bunk" : "Don't bunk"} · skip → {afterSkipPercentage}%
            </div>
          )}
          {!isRecorded && bunkReason && (
            <div className="font-body text-[12px] text-ink-faint mb-2">
              {bunkReason}
            </div>
          )}
          {isRecorded ? (
            <div className="flex items-center justify-between">
              <span
                className={cn(
                  "font-display text-[13px] font-bold uppercase tracking-[0.06em]",
                  canBunk ? "text-safe" : "text-danger"
                )}
              >
                {canBunk ? "Safe to bunk" : "Don't bunk"}
              </span>
              <span
                className={cn(
                  "font-display text-[12px] font-semibold",
                  canBunk ? "text-safe/70" : "text-danger/70"
                )}
              >
                {subject.safeBunks > 0
                  ? `${subject.safeBunks} bunk${subject.safeBunks !== 1 ? "s" : ""} available`
                  : `${subject.attended}/${subject.total} attended`}
              </span>
            </div>
          ) : (
            <div className="flex items-center gap-2">
              <button
                onClick={() => onRecord(subject.id, "present")}
                disabled={isRecording}
                className={cn(
                  "nb-btn flex-1 py-2.5 text-[12px] font-bold",
                  "border-safe text-safe hover:bg-safe hover:text-white",
                  "disabled:opacity-40 disabled:pointer-events-none"
                )}
              >
                {isRecording ? "Saving..." : "Present"}
              </button>
              <button
                onClick={() => onRecord(subject.id, "absent")}
                disabled={isRecording}
                className={cn(
                  "nb-btn flex-1 py-2.5 text-[12px] font-bold",
                  "border-danger text-danger hover:bg-danger hover:text-white",
                  "disabled:opacity-40 disabled:pointer-events-none"
                )}
              >
                {isRecording ? "Saving..." : "Absent"}
              </button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
