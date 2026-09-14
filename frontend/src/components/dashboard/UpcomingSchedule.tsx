import { useState, useEffect } from "react";
import { fetchTodayForecast } from "../../lib/api";
import { cn } from "../../lib/utils";
import type { TodayForecastResponse } from "../../types";

const UPCOMING_DAYS = 7;

/**
 * Upcoming schedule — display only.
 *
 * Each day is resolved by GET /api/forecast/today on the backend
 * (override → holiday → blackout → recurring timetable, batch-resolved
 * labs). This component performs NO schedule resolution itself: it only
 * renders what the engine returns, including the override label
 * ("Saturday timetable applies"), holiday state, and blackout state.
 * Generating the next-7 date strings is plain calendar iteration, not
 * schedule logic.
 */
function upcomingISOs(): string[] {
  const out: string[] = [];
  const d = new Date();
  for (let i = 1; i <= UPCOMING_DAYS; i++) {
    const t = new Date(d);
    t.setDate(d.getDate() + i);
    const m = String(t.getMonth() + 1).padStart(2, "0");
    const day = String(t.getDate()).padStart(2, "0");
    out.push(`${t.getFullYear()}-${m}-${day}`);
  }
  return out;
}

function capitalize(s: string): string {
  return s.length > 0 ? s[0].toUpperCase() + s.slice(1) : s;
}

function formatDay(iso: string): string {
  const d = new Date(iso + "T00:00:00");
  return d.toLocaleDateString("en-US", {
    weekday: "short",
    month: "short",
    day: "numeric",
  });
}

function DayStatus({ day }: { day: TodayForecastResponse }) {
  if (day.is_blackout) {
    return (
      <div className="font-body text-[12px] text-danger mt-0.5">
        {day.blackout_title ?? "Exam / event day"} · No attendance classes
      </div>
    );
  }
  if (day.is_holiday) {
    return (
      <div className="font-body text-[12px] text-ink-muted mt-0.5">
        Holiday · No classes
      </div>
    );
  }
  if (day.is_override && day.effective_day) {
    return (
      <div className="font-body text-[12px] text-warn mt-0.5">
        {capitalize(day.effective_day)} timetable applies
      </div>
    );
  }
  return null;
}

export function UpcomingSchedule() {
  const [days, setDays] = useState<TodayForecastResponse[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    Promise.all(upcomingISOs().map((iso) => fetchTodayForecast(iso)))
      .then((res) => {
        if (!cancelled) setDays(res);
      })
      .catch(() => {
        if (!cancelled) setDays([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <section className="px-4 mb-6">
      <h2 className="font-display text-[11px] font-bold uppercase tracking-[0.15em] text-ink-faint mb-3">
        Upcoming
      </h2>

      {days === null ? (
        <div className="nb-card-static px-5 py-6 text-center">
          <p className="font-body text-[13px] text-ink-faint animate-pulse">Loading...</p>
        </div>
      ) : days.length === 0 ? (
        <div className="nb-card-static px-5 py-6 text-center">
          <p className="font-body text-[13px] text-ink-faint">Nothing coming up.</p>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {days.map((day) => (
            <div key={day.date} className="nb-card-static px-4 py-3">
              <div className="font-display text-[13px] font-bold text-ink">
                {formatDay(day.date)}
              </div>
              <DayStatus day={day} />
              {!day.is_blackout && !day.is_holiday && (
                day.classes.length === 0 ? (
                  <p className="font-body text-[12px] text-ink-faint mt-1">
                    No attendance classes.
                  </p>
                ) : (
                  <div className="mt-1.5 flex flex-col">
                    {day.classes.map((c) => (
                      <div
                        key={`${c.subject_id}-${c.start_time}`}
                        className="flex items-center justify-between gap-3 py-1 border-t border-border-soft first:border-t-0"
                      >
                        <span
                          className={cn(
                            "font-display text-[13px] font-semibold text-ink truncate",
                          )}
                        >
                          {c.subject_name}
                          {c.is_lab && (
                            <span className="ml-1.5 font-display text-[10px] font-bold uppercase tracking-[0.06em] text-ink-faint">
                              Lab
                            </span>
                          )}
                        </span>
                        <span className="font-body text-[12px] text-ink-faint flex-shrink-0">
                          {c.start_time}–{c.end_time}
                        </span>
                      </div>
                    ))}
                  </div>
                )
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
