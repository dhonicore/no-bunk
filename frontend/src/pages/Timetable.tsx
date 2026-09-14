import { useState, useEffect } from "react";
import { fetchWeekTimetable } from "../lib/api";
import type { WeekTimetableResponse } from "../types";
import { BottomNav } from "../components/dashboard/BottomNav";

/**
 * Weekly timetable — display only.
 *
 * Every row comes from GET /api/timetable/week, which is generated from
 * the SAME backend entries the schedule engine resolves. Labs are
 * batch-resolved server-side for the logged-in student: an A2 student
 * only ever receives A2 lab rows here. No override/holiday/blackout or
 * lab-rotation logic exists in this file by design.
 */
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
    <div className="min-h-dvh bg-bg pb-16">
      <div className="px-4 py-3 flex items-center justify-between border-b-2 border-border bg-surface">
        <span className="font-display text-[13px] font-bold uppercase tracking-[0.18em]">
          NoBunk
        </span>
      </div>

      <header className="px-4 pt-5 pb-2">
        <h1 className="font-display text-[26px] font-bold tracking-[-0.03em] leading-tight text-ink">
          Timetable
        </h1>
        {week && (
          <p className="font-body text-[12px] text-ink-faint mt-0.5">
            Section {week.section}
            {week.batch ? ` · Batch ${week.batch}` : ""} · 2-hour labs count as one class
          </p>
        )}
      </header>

      {error && (
        <section className="px-4 mt-3">
          <div className="nb-card-static px-5 py-6 text-center">
            <p className="font-display text-[14px] font-bold text-danger">{error}</p>
          </div>
        </section>
      )}

      {/* ── Weekly timetable (same backend data as the engine) ── */}
      <section className="px-4 mb-6 mt-3">
        <h2 className="font-display text-[11px] font-bold uppercase tracking-[0.15em] text-ink-faint mb-3">
          Weekly
        </h2>
        {!week ? (
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="font-display text-[14px] font-bold text-ink-faint animate-pulse">
              Loading timetable...
            </p>
          </div>
        ) : (
          <div className="flex flex-col gap-3">
            {week.days.map((day) => (
              <div key={day.day_of_week} className="nb-card-static px-4 py-3">
                <div className="font-display text-[12px] font-bold uppercase tracking-[0.12em] text-ink-muted mb-1.5">
                  {day.day_name}
                </div>
                {day.classes.length === 0 ? (
                  <p className="font-body text-[13px] text-ink-faint">
                    No attendance classes.
                  </p>
                ) : (
                  <div className="flex flex-col">
                    {day.classes.map((c) => (
                      <div
                        key={`${c.subject_id}-${c.start_time}`}
                        className="flex items-center justify-between gap-3 py-1.5 border-t border-border-soft first:border-t-0"
                      >
                        <div className="min-w-0">
                          <span className="font-display text-[14px] font-semibold text-ink block truncate">
                            {c.subject_name}
                            {c.is_lab && (
                              <span className="ml-1.5 font-display text-[10px] font-bold uppercase tracking-[0.06em] text-ink-faint">
                                Lab
                              </span>
                            )}
                          </span>
                          <span className="font-body text-[12px] text-ink-faint">
                            {c.room ? `${c.room} · ` : ""}
                            {c.batch ? `Batch ${c.batch}` : "All batches"}
                          </span>
                        </div>
                        <span className="font-body text-[13px] text-ink-muted flex-shrink-0">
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

      <BottomNav />
    </div>
  );
}
