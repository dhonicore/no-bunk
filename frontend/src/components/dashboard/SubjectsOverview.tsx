import { useMemo, useState } from "react";
import { ChevronDown } from "lucide-react";
import type { SubjectForecast } from "../../types";
import { cn } from "../../lib/utils";
import { formatPct } from "../../lib/useAnimatedNumber";

// Display order only — calculations untouched. Trouble surfaces first so it
// is scannable; alphabetical within a group keeps the order stable.

interface SubjectsOverviewProps {
  subjects: SubjectForecast[];
  /** True while the shown numbers belong to a previous target. Dims the
      list so stale values aren't read as the new forecast. */
  updating?: boolean;
  /** Backend-confirmed target these numbers were computed for. Changing
      it replays the entrance fade on the fresh forecast. */
  forecastKey?: string | number;
}

type Tone = "safe" | "warn" | "danger" | "muted";

function toneFor(s: SubjectForecast): Tone {
  if (!s.has_data) return "muted";
  // An older backend may omit the exact goal flag. Never imply safety from
  // a missing value; the row stays muted until the flag is present.
  if (typeof s.below_target !== "boolean") return "muted";
  if (s.below_target) return s.attainable ? "warn" : "danger";
  // Above goal but no safe absence left: near the goal, not in danger.
  // The class-level verdict may still be "Attend"; the subject itself is
  // above target, so red would overstate the situation.
  return s.can_bunk_today ? "safe" : "warn";
}

const TONE_RANK: Record<Tone, number> = { danger: 0, warn: 1, safe: 2, muted: 3 };

const toneText: Record<Tone, string> = {
  safe: "text-safe",
  warn: "text-warn",
  danger: "text-danger",
  muted: "text-ink-faint",
};

const toneDot: Record<Tone, string> = {
  safe: "bg-safe",
  warn: "bg-warn",
  danger: "bg-danger",
  muted: "bg-ink-faint",
};

function SubjectRow({ s, updating }: { s: SubjectForecast; updating: boolean }) {
  const [open, setOpen] = useState(false);
  const tone = updating ? "muted" : toneFor(s);
  const goal = s.planning_target ?? 85;
  const noData = !s.has_data;
  const hasNext = s.next_class !== null;
  const belowKnown = typeof s.below_target === "boolean";

  const nextVerdict = updating
    ? "Updating…"
    : noData
      ? "No data yet"
      : !belowKnown
        ? "Status updating"
        : !hasNext
          ? "No upcoming class"
          : s.below_target
            ? s.attainable
              ? "Attend to recover"
              : "Attend"
            : s.can_bunk_today
              ? "Safe to miss"
              : "Attend";

  const semesterLine = updating
    ? "Updating…"
    : noData
      ? "—"
      : !belowKnown
        ? "Status updating"
        : s.remaining_classes === 0
          ? s.below_target
            ? "No classes left to recover"
            : "No classes left"
          : s.below_target
            ? s.attainable
              ? `${s.required_remaining_attendance} of ${s.remaining_classes} to reach goal`
              : "Goal out of reach"
            : `Can miss ${s.max_future_absences} of ${s.remaining_classes}`;

  return (
    <div>
      <button
        type="button"
        onClick={() => setOpen((v) => !v)}
        aria-expanded={open}
        aria-label={`${s.name} details`}
        className="nb-pressable nb-focusable flex min-h-14 w-full items-center gap-3 px-4 py-3 text-left"
      >
        <span aria-hidden="true" className={cn("h-2 w-2 flex-shrink-0 rounded-full", toneDot[tone])} />
        <span className="min-w-0 flex-1">
          <span className="block truncate text-[14px] font-semibold text-ink">
            {s.name}
            {s.is_lab && <span className="ml-1.5 text-[10px] font-medium text-ink-faint">Lab</span>}
          </span>
          <span className="mt-0.5 block truncate text-[11px] text-ink-faint tabular-nums">
            {noData
              ? "No attendance recorded"
              : `${s.present}/${s.conducted} attended · ${s.remaining_classes} left`}
          </span>
        </span>
        <span className={cn("text-[15px] font-semibold tabular-nums flex-shrink-0", toneText[tone])}>
          {noData ? "—" : `${formatPct(s.current_percentage)}%`}
        </span>
        <ChevronDown
          size={16}
          aria-hidden="true"
          className={cn(
            "flex-shrink-0 text-ink-faint transition-transform duration-150",
            open && "rotate-180",
          )}
        />
      </button>

      {open && (
        <div className="nb-row-enter px-4 pb-4">
          {!noData && (
            <div
              className="nb-progress mb-4"
              role="progressbar"
              aria-label={`Current attendance in ${s.name}`}
              aria-valuemin={0}
              aria-valuemax={100}
              aria-valuenow={Math.round(s.current_percentage)}
            >
              <div
                className="nb-progress-fill"
                style={{ width: `${Math.min(100, Math.max(0, s.current_percentage))}%` }}
              />
              <span
                aria-hidden="true"
                className="nb-progress-marker"
                style={{ left: `${Math.min(100, Math.max(0, goal))}%` }}
              />
            </div>
          )}

          <div className="grid grid-cols-2 gap-x-4 gap-y-3">
            <div>
              <div className="text-[10px] font-semibold uppercase tracking-[0.08em] text-ink-faint">
                Next class
              </div>
              <div className={cn("mt-0.5 text-[13px] font-semibold", toneText[tone])}>
                {nextVerdict}
              </div>
              {!noData && hasNext && (
                <div className="text-[11px] text-ink-faint tabular-nums">
                  {formatPct(s.after_skip_percentage)}% if missed
                </div>
              )}
            </div>
            <div>
              <div className="text-[10px] font-semibold uppercase tracking-[0.08em] text-ink-faint">
                {s.below_target ? "Remaining to goal" : "Semester allowance"}
              </div>
              <div className="mt-0.5 text-[13px] font-semibold text-ink tabular-nums">
                {semesterLine}
              </div>
              <div className="text-[11px] text-ink-faint tabular-nums">
                Goal {formatPct(goal)}%
              </div>
            </div>
          </div>

          {s.next_class && (
            <p className="mt-3 text-[11px] text-ink-faint tabular-nums">
              Next scheduled: {s.next_class.date} · {s.next_class.start_time.slice(0, 5)}
              {s.next_class.room ? ` · ${s.next_class.room}` : ""}
            </p>
          )}
        </div>
      )}
    </div>
  );
}

export function SubjectsOverview({ subjects, updating = false, forecastKey = "base" }: SubjectsOverviewProps) {
  const ordered = useMemo(
    () =>
      [...subjects].sort(
        (a, b) =>
          TONE_RANK[toneFor(a)] - TONE_RANK[toneFor(b)] ||
          a.name.localeCompare(b.name),
      ),
    [subjects],
  );

  if (subjects.length === 0) return null;

  return (
    // Fades in when the progressive semester payload arrives instead of
    // popping the layout below it.
    <section className="px-4 mb-5 nb-fade">
      <h2 className="text-[11px] font-semibold text-ink-muted uppercase tracking-[0.1em] mb-3 px-0.5">
        All subjects
      </h2>
      <div
        key={forecastKey}
        className={cn(
          "nb-card-static nb-divide overflow-hidden nb-fade transition-opacity duration-200",
          updating && "opacity-60",
        )}
      >
        {ordered.map((s) => (
          <SubjectRow key={s.subject_id} s={s} updating={updating} />
        ))}
      </div>
    </section>
  );
}
