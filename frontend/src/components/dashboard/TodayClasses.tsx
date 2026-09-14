import type { TodayClass } from "../../types";
import { TodayClassCard } from "./TodayClassCard";

interface TodayClassesProps {
  classes: TodayClass[];
  isHoliday: boolean;
  holidayLabel?: string;
  loading: boolean;
  recordingId: string | null;
  onRecord: (subjectId: string, status: "present" | "absent") => void;
}

export function TodayClasses({ classes, isHoliday, holidayLabel, loading, recordingId, onRecord }: TodayClassesProps) {
  if (loading) {
    return (
      <section className="px-4 mb-6">
        <h2 className="font-display text-[11px] font-bold uppercase tracking-[0.15em] text-ink-faint mb-3">
          Today
        </h2>
        <div className="nb-card-static px-5 py-8 text-center">
          <p className="font-display text-[14px] font-bold text-ink-faint animate-pulse">
            Loading schedule...
          </p>
        </div>
      </section>
    );
  }

  if (isHoliday) {
    return (
      <section className="px-4 mb-6">
        <h2 className="font-display text-[11px] font-bold uppercase tracking-[0.15em] text-ink-faint mb-3">
          Today
        </h2>
        <div className="nb-card-static px-5 py-8 text-center">
          <p className="font-display text-[15px] font-bold text-ink mb-1">
            {holidayLabel ?? "Holiday today."}
          </p>
          <p className="font-body text-[13px] text-ink-faint">
            No classes scheduled.
          </p>
        </div>
      </section>
    );
  }

  return (
    <section className="px-4 mb-6">
      <h2 className="font-display text-[11px] font-bold uppercase tracking-[0.15em] text-ink-faint mb-3">
        Today
      </h2>

      {classes.length === 0 ? (
        <div className="nb-card-static px-5 py-8 text-center">
          <p className="font-display text-[15px] font-bold text-ink mb-1">
            No classes today.
          </p>
          <p className="font-body text-[13px] text-ink-faint">
            Enjoy your day off.
          </p>
        </div>
      ) : (
        <div className="flex flex-col gap-3">
          {classes.map((classItem, index) => (
            <TodayClassCard
              key={classItem.id}
              classItem={classItem}
              index={index}
              isRecording={recordingId === classItem.subject.id}
              onRecord={onRecord}
            />
          ))}
        </div>
      )}
    </section>
  );
}
