import type { SubjectForecast } from "../../types";
import { cn } from "../../lib/utils";

interface SemesterSectionProps {
  subjects: SubjectForecast[];
  target: number;
  phaseName: string;
}

function formatNextClass(next: SubjectForecast["next_class"]): string {
  if (!next) return "No more classes";
  const d = new Date(next.date + "T00:00:00");
  const day = d.toLocaleDateString("en-US", { weekday: "short" });
  const date = d.toLocaleDateString("en-US", { month: "short", day: "numeric" });
  return `${day} ${date} · ${next.start_time}`;
}

export function SemesterSection({ subjects, target, phaseName }: SemesterSectionProps) {
  if (subjects.length === 0) return null;

  return (
    <section className="px-4 mb-6">
      <h2 className="font-display text-[11px] font-bold uppercase tracking-[0.15em] text-ink-faint mb-3">
        {phaseName} Attendance · target {target}%
      </h2>
      <div className="flex flex-col gap-2">
        {subjects.map((s) => {
          const noData = !s.has_data;
          return (
            <div key={s.subject_id} className="nb-card-static px-4 py-3">
              <div className="flex items-baseline justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <span className="font-display text-[15px] font-bold text-ink truncate block">
                    {s.name}
                  </span>
                  <span className="font-body text-[12px] text-ink-faint">
                    {noData
                      ? "No attendance recorded"
                      : `${s.present}/${s.conducted} attended · ${s.remaining_classes} classes left`}
                  </span>
                </div>
                <div className="text-right flex-shrink-0">
                  {!noData && (
                    <span className="font-display text-[22px] font-bold text-ink">
                      {s.current_percentage}
                      <span className="text-[14px]">%</span>
                    </span>
                  )}
                </div>
              </div>
              {!noData && (
                <div className="flex items-center justify-between gap-3 mt-1.5">
                  <span
                    className={cn(
                      "font-display text-[12px] font-bold",
                      s.status === "danger" ? "text-danger" : "text-safe"
                    )}
                  >
                    {s.status === "danger"
                      ? s.attainable
                        ? `Attend ${s.required_remaining_attendance} of next ${s.remaining_classes}`
                        : "Target out of reach"
                      : `${s.max_future_absences} safe ${s.max_future_absences === 1 ? "absence" : "absences"} left`}
                  </span>
                  <span className="font-body text-[12px] text-ink-faint flex-shrink-0">
                    Next: {formatNextClass(s.next_class)}
                  </span>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}
