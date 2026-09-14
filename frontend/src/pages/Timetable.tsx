import { useState, useEffect, useCallback } from "react";
import {
  fetchWeekTimetable,
  fetchTodayForecast,
} from "../lib/api";
import type {
  WeekTimetableResponse,
  TodayForecastResponse,
} from "../types";
import { BottomNav } from "../components/dashboard/BottomNav";
import { cn } from "../lib/utils";

function todayISO(): string {
  const d = new Date();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

function formatLongDate(iso: string): string {
  const d = new Date(iso + "T00:00:00");
  return d.toLocaleDateString("en-US", {
    weekday: "long",
    month: "short",
    day: "numeric",
  });
}

export function Timetable() {
  const [week, setWeek] = useState<WeekTimetableResponse | null>(null);
  const [selectedDate, setSelectedDate] = useState<string>(todayISO());
  const [dayView, setDayView] = useState<TodayForecastResponse | null>(null);
  const [dayLoading, setDayLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    fetchWeekTimetable()
      .then(setWeek)
      .catch((err) =>
        setError(err instanceof Error ? err.message : "Failed to load timetable")
      );
  }, []);

  const loadDay = useCallback(async (iso: string) => {
    setDayLoading(true);
    try {
      const res = await fetchTodayForecast(iso);
      setDayView(res);
    } catch {
      setDayView(null);
    } finally {
      setDayLoading(false);
    }
  }, []);

  useEffect(() => {
    loadDay(selectedDate);
  }, [selectedDate, loadDay]);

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

      {/* ── Check a specific date (engine-resolved, not day-of-week) ── */}
      <section className="px-4 mb-6 mt-3">
        <h2 className="font-display text-[11px] font-bold uppercase tracking-[0.15em] text-ink-faint mb-3">
          Check a date
        </h2>
        <input
          type="date"
          value={selectedDate}
          onChange={(e) => e.target.value && setSelectedDate(e.target.value)}
          className="nb-card-static w-full px-4 py-3 font-body text-[14px] text-ink bg-surface"
        />
        <div className="mt-3">
          {dayLoading ? (
            <div className="nb-card-static px-5 py-6 text-center">
              <p className="font-body text-[13px] text-ink-faint animate-pulse">Loading...</p>
            </div>
          ) : dayView ? (
            <div className="nb-card-static px-4 py-3">
              <div className="font-display text-[14px] font-bold text-ink">
                {formatLongDate(dayView.date)}
              </div>
              {dayView.is_override && dayView.effective_day && (
                <div className="font-body text-[12px] text-warn mt-0.5">
                  {dayView.effective_day} timetable applies
                </div>
              )}
              {dayView.is_blackout && (
                <div className="font-body text-[12px] text-danger mt-0.5">
                  {dayView.blackout_title ?? "No classes — exam/event day"}
                </div>
              )}
              {dayView.is_holiday && !dayView.is_blackout && (
                <div className="font-body text-[12px] text-ink-muted mt-0.5">
                  Holiday — no classes
                </div>
              )}
              <div className="mt-2 flex flex-col gap-1.5">
                {dayView.classes.length === 0 ? (
                  <p className="font-body text-[13px] text-ink-faint">
                    No attendance classes this day.
                  </p>
                ) : (
                  dayView.classes.map((c) => (
                    <div
                      key={`${c.subject_id}-${c.start_time}`}
                      className="flex items-center justify-between gap-3 py-1.5 border-t border-border-soft first:border-t-0"
                    >
                      <div className="min-w-0">
                        <span className="font-display text-[13px] font-semibold text-ink block truncate">
                          {c.subject_name}
                          {c.is_lab && (
                            <span className="ml-1.5 font-display text-[10px] font-bold uppercase tracking-[0.06em] text-ink-faint">
                              Lab
                            </span>
                          )}
                        </span>
                        <span className="font-body text-[12px] text-ink-faint">
                          {c.start_time} — {c.end_time}
                          {c.room ? ` · ${c.room}` : ""}
                        </span>
                      </div>
                      <span
                        className={cn(
                          "font-display text-[11px] font-bold uppercase tracking-[0.06em] flex-shrink-0",
                          c.can_bunk_today ? "text-safe" : "text-danger"
                        )}
                      >
                        {c.recorded_status
                          ? c.recorded_status
                          : c.can_bunk_today
                            ? "Bunkable"
                            : "Attend"}
                      </span>
                    </div>
                  ))
                )}
              </div>
            </div>
          ) : null}
        </div>
      </section>

      {/* ── Weekly timetable (same backend data as the engine) ── */}
      <section className="px-4 mb-6">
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
