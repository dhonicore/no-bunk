import { useState, useEffect } from "react";
import { fetchUpcomingForecast } from "../../lib/api";
import { cn } from "../../lib/utils";
import type { TodayForecastResponse } from "../../types";

const UPCOMING_DAYS = 7;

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
      <span className="text-[12px] text-danger">
        {day.blackout_title ?? "Exam day"}
      </span>
    );
  }
  if (day.is_holiday) {
    return <span className="text-[12px] text-ink-faint">Holiday</span>;
  }
  if (day.is_override && day.effective_day) {
    return (
      <span className="text-[12px] text-warn">
        {capitalize(day.effective_day)} timetable
      </span>
    );
  }
  return null;
}

export function UpcomingSchedule() {
  const [days, setDays] = useState<TodayForecastResponse[] | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchUpcomingForecast(UPCOMING_DAYS)
      .then((res) => {
        if (!cancelled) setDays(res.days);
      })
      .catch(() => {
        if (!cancelled) setDays([]);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  return (
    <section className="px-5 mb-6">
      <h2 className="text-[13px] font-semibold text-ink-muted mb-3 px-0.5">
        Upcoming
      </h2>

      {days === null ? (
        <div className="nb-card-static px-5 py-6 text-center">
          <p className="text-[13px] text-ink-faint animate-pulse">Loading...</p>
        </div>
      ) : days.length === 0 ? (
        <div className="nb-card-static px-5 py-6 text-center">
          <p className="text-[13px] text-ink-faint">Nothing coming up.</p>
        </div>
      ) : (
        <div className="flex flex-col gap-1.5">
          {days.map((day) => (
            <div key={day.date} className="nb-card-static px-4 py-3">
              <div className="flex items-center justify-between gap-3 mb-0.5">
                <span className="text-[13px] font-semibold text-ink">
                  {formatDay(day.date)}
                </span>
                <DayStatus day={day} />
              </div>
              {!day.is_blackout && !day.is_holiday && day.classes.length > 0 && (
                <div className="mt-1.5">
                  {day.classes.map((c) => (
                    <div
                      key={`${c.subject_id}-${c.start_time}`}
                      className="flex items-center justify-between gap-3 py-0.5"
                    >
                      <span className="text-[12px] text-ink-muted truncate">
                        {c.subject_name}
                        {c.is_lab && (
                          <span className="ml-1 text-[10px] text-ink-faint font-medium">
                            Lab
                          </span>
                        )}
                      </span>
                      <span className="text-[11px] text-ink-faint flex-shrink-0">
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
  );
}
