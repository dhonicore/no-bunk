import { useCachedQuery } from "../lib/useCachedQuery";
import { fetchWeekTimetable } from "../lib/api";
import { formatTime } from "../lib/utils";
import { useDocumentTitle } from "../lib/useDocumentTitle";
import { useMinuteClock } from "../lib/useMinuteClock";

const fetcherWeekTimetable = () => fetchWeekTimetable();

function minutesOf(time: string): number | null {
  const [h, m] = time.split(":").map(Number);
  if (Number.isNaN(h) || Number.isNaN(m)) return null;
  return h * 60 + m;
}

export function Timetable() {
  useDocumentTitle("Timetable");
  const { data: week, error, refetch } = useCachedQuery("week-timetable", fetcherWeekTimetable);
  const now = useMinuteClock();
  const todayName = now.toLocaleDateString("en-US", { weekday: "long" });
  const nowMinutes = now.getHours() * 60 + now.getMinutes();

  return (
    <div>
      <header className="px-4 pt-5 pb-3">
        <h1 className="font-display text-[27px] font-semibold tracking-[-0.025em] leading-tight text-ink">
          Timetable
        </h1>
        {/* Reserved line-height avoids a layout shift when the
            section label arrives with the data. */}
        <p className="text-[12px] text-ink-faint mt-1 min-h-[18px]">
          {week && (
            <>
              Section {week.section}
              {week.batch ? ` · Batch ${week.batch}` : ""}
            </>
          )}
        </p>
      </header>

      {error && (
        <section className="px-4 mt-3">
          <div className="nb-card-static px-5 py-6 text-center">
            <p className="text-[14px] font-medium text-danger">{error}</p>
            <button
              type="button"
              onClick={() => void refetch()}
              className="nb-btn nb-focusable nb-btn-secondary mt-4 px-4 text-[13px] font-semibold"
            >
              Retry
            </button>
          </div>
        </section>
      )}

      <section className="px-4 mb-6 mt-2">
        <h2 className="text-[11px] font-semibold text-ink-muted uppercase tracking-[0.1em] mb-3 px-0.5">
          Weekly
        </h2>
        {!week ? (
          <div
            className="nb-card-static nb-divide overflow-hidden"
            aria-busy="true"
            aria-label="Loading timetable"
            data-testid="timetable-skeleton"
          >
            {[0, 1, 2].map((i) => (
              <div key={i} className="px-4 py-4">
                <div className="h-3 w-16 rounded bg-surface-elevated animate-pulse mb-2" />
                <div className="h-3 w-3/4 rounded bg-surface-elevated animate-pulse mb-1.5" />
                <div className="h-3 w-1/2 rounded bg-surface-elevated animate-pulse" />
              </div>
            ))}
          </div>
        ) : (
          <div className="nb-card-static nb-divide overflow-hidden">
            {week.days.map((day) => {
              const isToday = day.day_name.toLowerCase() === todayName.toLowerCase();
              return (
                <div
                  key={day.day_of_week}
                  className={isToday ? "border-l-2 border-l-accent px-4 py-3" : "px-4 py-3"}
                >
                  <div className="mb-1.5 flex items-center gap-2">
                    <span
                      className={
                        isToday
                          ? "text-[12px] font-semibold text-accent"
                          : "text-[12px] font-semibold text-ink-muted"
                      }
                    >
                      {day.day_name}
                    </span>
                    {isToday && (
                      <span className="text-[10px] font-semibold uppercase tracking-[0.08em] text-accent">
                        Today
                      </span>
                    )}
                  </div>
                  {day.classes.length === 0 ? (
                    <p className="text-[12px] text-ink-faint">
                      {day.is_holiday
                        ? "Holiday — no attendance classes."
                        : "No attendance classes."}
                    </p>
                  ) : (
                    <div className="flex flex-col gap-0.5">
                      {day.classes.map((c) => {
                        const start = minutesOf(c.start_time);
                        const end = minutesOf(c.end_time);
                        const current =
                          isToday &&
                          start !== null &&
                          end !== null &&
                          nowMinutes >= start &&
                          nowMinutes < end;
                        return (
                          <div
                            key={`${c.subject_id}-${c.start_time}`}
                            aria-current={current ? "true" : undefined}
                            className={
                              current
                                ? "-mx-2 flex items-start justify-between gap-2 rounded-lg bg-accent-dim px-2 py-1.5"
                                : "flex items-start justify-between gap-2 py-0.5"
                            }
                          >
                            <div className="min-w-0 flex-1">
                              <span
                                className={
                                  current
                                    ? "text-[13px] font-semibold text-accent leading-tight"
                                    : "text-[13px] font-medium text-ink leading-tight"
                                }
                              >
                                {c.subject_name}
                                {c.is_lab && (
                                  <span className="ml-1 text-[10px] text-ink-faint font-medium">
                                    Lab
                                  </span>
                                )}
                              </span>
                              {(c.room || c.batch) && (
                                <span className="text-[11px] text-ink-faint block leading-tight">
                                  {[c.room, c.batch ? `Batch ${c.batch}` : "All batches"]
                                    .filter(Boolean)
                                    .join(" · ")}
                                </span>
                              )}
                            </div>
                            <span className="text-[12px] text-ink-muted flex-shrink-0 tabular-nums leading-tight mt-px text-right">
                              {current && (
                                <span className="block text-[10px] font-semibold uppercase tracking-[0.08em] text-accent">
                                  Now
                                </span>
                              )}
                              {formatTime(c.start_time)}–{formatTime(c.end_time)}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>
    </div>
  );
}
