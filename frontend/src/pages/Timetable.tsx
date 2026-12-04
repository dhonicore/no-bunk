import { useCachedQuery } from "../lib/useCachedQuery";
import { fetchWeekTimetable } from "../lib/api";
import { formatTime } from "../lib/utils";
import { useDocumentTitle } from "../lib/useDocumentTitle";

const fetcherWeekTimetable = () => fetchWeekTimetable();

export function Timetable() {
  useDocumentTitle("Timetable");
  const { data: week, error, refetch } = useCachedQuery("week-timetable", fetcherWeekTimetable);

  return (
    <div>
      <header className="px-5 pt-6 pb-3">
        <h1 className="text-[28px] font-bold tracking-[-0.02em] leading-tight text-ink">
          Timetable
        </h1>
        {/* Reserved line-height avoids a layout shift when the
            section label arrives with the data. */}
        <p className="text-[12px] text-ink-faint mt-0.5 min-h-[18px]">
          {week && (
            <>
              Section {week.section}
              {week.batch ? ` · Batch ${week.batch}` : ""}
            </>
          )}
        </p>
      </header>

      {error && (
        <section className="px-5 mt-3">
          <div className="nb-card-static px-5 py-6 text-center">
            <p className="text-[14px] font-medium text-danger">{error}</p>
            <button
              type="button"
              onClick={() => void refetch()}
              className="nb-btn nb-focusable nb-btn-secondary mt-4 px-4 py-2 text-[13px] font-semibold"
            >
              Retry
            </button>
          </div>
        </section>
      )}

      <section className="px-5 mb-6 mt-2">
        <h2 className="text-[11px] font-semibold text-ink-muted uppercase tracking-wider mb-3 px-0.5">
          Weekly
        </h2>
        {!week ? (
          <div
            className="flex flex-col gap-2"
            aria-busy="true"
            aria-label="Loading timetable"
            data-testid="timetable-skeleton"
          >
            {[0, 1, 2].map((i) => (
              <div key={i} className="nb-card-static px-4 py-3">
                <div className="h-3 w-16 rounded bg-surface-elevated animate-pulse mb-2" />
                <div className="h-3 w-3/4 rounded bg-surface-elevated animate-pulse mb-1.5" />
                <div className="h-3 w-1/2 rounded bg-surface-elevated animate-pulse" />
              </div>
            ))}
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
                    {day.is_holiday
                      ? "Holiday — no attendance classes."
                      : "No attendance classes."}
                  </p>
                ) : (
                  <div className="flex flex-col gap-0.5">
                    {day.classes.map((c) => (
                      <div
                        key={`${c.subject_id}-${c.start_time}`}
                        className="flex items-start justify-between gap-2 py-0.5"
                      >
                        <div className="min-w-0 flex-1">
                          <span className="text-[13px] font-medium text-ink leading-tight">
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
                        <span className="text-[12px] text-ink-muted flex-shrink-0 tabular-nums leading-tight mt-px">
                          {formatTime(c.start_time)}–{formatTime(c.end_time)}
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
