import type { SubjectForecast } from "../../types";
import { cn } from "../../lib/utils";

interface SubjectsOverviewProps {
  subjects: SubjectForecast[];
  /** True while the shown numbers belong to a previous target. Dims the
      list so stale values aren't read as the new forecast. */
  updating?: boolean;
  /** Backend-confirmed target these numbers were computed for. Changing
      it replays the entrance fade on the fresh forecast. */
  forecastKey?: string | number;
}

export function SubjectsOverview({ subjects, updating = false, forecastKey = "base" }: SubjectsOverviewProps) {
  if (subjects.length === 0) return null;

  return (
    // Fades in when the progressive semester payload arrives instead of
    // popping the layout below it.
    <section className="px-5 mb-5 nb-fade">
      <h2 className="text-[13px] font-semibold text-ink-muted mb-3 px-0.5">
        All subjects
      </h2>
      <div
        key={forecastKey}
        className={cn(
          "flex flex-col gap-1.5 nb-fade transition-opacity duration-200",
          updating && "opacity-60",
        )}
      >
        {subjects.map((s) => {
          const noData = !s.has_data;
          return (
            <div key={s.subject_id} className="nb-card-static px-4 py-3">
              <div className="flex items-center justify-between gap-3">
                <div className="min-w-0 flex-1">
                  <span className="text-[14px] font-semibold text-ink truncate block">
                    {s.name}
                  </span>
                  <span className="text-[12px] text-ink-faint">
                    {noData
                      ? "No attendance recorded"
                      : `${s.present}/${s.conducted} attended · ${s.remaining_classes} left`}
                  </span>
                </div>
                <div className="text-right flex-shrink-0">
                  {!noData && (
                    <span className="text-[20px] font-bold text-ink">
                      {s.current_percentage}
                      <span className="text-[13px] text-ink-muted">%</span>
                    </span>
                  )}
                </div>
              </div>
              {!noData && (
                <div className="mt-1.5">
                  <span
                    className={cn(
                      "text-[12px] font-medium",
                      s.status === "danger" ? "text-danger" : "text-safe"
                    )}
                  >
                    {s.status === "danger"
                      ? s.attainable
                        ? `Attend ${s.required_remaining_attendance} of ${s.remaining_classes} remaining semester classes`
                        : "Target out of reach"
                      : s.max_future_absences > 0
                        ? `Can miss ${s.max_future_absences} more`
                        : "No absences left"}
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
