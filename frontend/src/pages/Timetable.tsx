import { useState, useEffect } from "react";
import { fetchWeekTimetable } from "../lib/api";
import type { WeekTimetableResponse } from "../types";

export function Timetable() {
  const [week, setWeek] = useState<WeekTimetableResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchWeekTimetable()
      .then(setWeek)
      .catch((err) =>
        setError(err instanceof Error ? err.message : "Failed to load timetable")
      );
  }, []);

  return (
    <div>
      <header className="px-5 pt-6 pb-3">
        <h1 className="text-[28px] font-bold tracking-[-0.02em] leading-tight text-ink">
          Timetable
        </h1>
        {week && (
          <p className="text-[12px] text-ink-faint mt-0.5">
            Section {week.section}
            {week.batch ? ` · Batch ${week.batch}` : ""}
          </p>
        )}
      </header>

      {error && (
        <section className="px-5 mt-3">
          <div className="nb-card-static px-5 py-6 text-center">
            <p className="text-[14px] font-medium text-danger">{error}</p>
          </div>
        </section>
      )}

      <section className="px-5 mb-6 mt-2">
        <h2 className="text-[13px] font-semibold text-ink-muted mb-3 px-0.5">
          Weekly
        </h2>
        {!week ? (
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="text-[14px] font-medium text-ink-faint animate-pulse">
              Loading timetable...
            </p>
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            {week.days.map((day) => (
              <div key={day.day_of_week} className="nb-card-static px-4 py-3">
                <div className="text-[12px] font-semibold text-ink-muted mb-1.5">
                  {day.day_name}
                </div>
                {day.classes.length === 0 ? (
                  <p className="text-[12px] text-ink-faint">
                    No attendance classes.
                  </p>
                ) : (
                  <div className="flex flex-col">
                    {day.classes.map((c) => (
                      <div
                        key={`${c.subject_id}-${c.start_time}`}
                        className="flex items-center justify-between gap-3 py-1"
                      >
                        <div className="min-w-0">
                          <span className="text-[13px] font-medium text-ink block truncate">
                            {c.subject_name}
                            {c.is_lab && (
                              <span className="ml-1.5 text-[10px] text-ink-faint font-medium">
                                Lab
                              </span>
                            )}
                          </span>
                          <span className="text-[11px] text-ink-faint">
                            {c.room ? `${c.room} · ` : ""}
                            {c.batch ? `Batch ${c.batch}` : "All batches"}
                          </span>
                        </div>
                        <span className="text-[12px] text-ink-muted flex-shrink-0">
                          {c.start_time}–{c.end_time}
                        </span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
