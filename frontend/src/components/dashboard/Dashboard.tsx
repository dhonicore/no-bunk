import { useState, useCallback, useMemo, useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { ChevronRight } from "lucide-react";
import { useAuth } from "../../lib/auth";
import {
  fetchHome,
  mapDashboardResponse,
  recordAttendance,
  deleteAttendance,
  patchUser,
  attendanceErrorMessage,
} from "../../lib/api";
import { cn, useTodayISO } from "../../lib/utils";
import { useDocumentTitle } from "../../lib/useDocumentTitle";
import { useTapFeedback, useActionGate } from "../../lib/interaction";
import { useCachedQuery, invalidateCache } from "../../lib/useCachedQuery";
import { formatPct, useAnimatedNumber } from "../../lib/useAnimatedNumber";
import { Header } from "./Header";
import { TodayClassCard } from "./TodayClassCard";
import { SubjectsOverview } from "./SubjectsOverview";
import { verdictToneFor } from "../../lib/verdict";
import type {
  AttendanceStatus,
  SubjectAttendance,
  SubjectForecast,
  TodayClass,
  TodayForecastResponse,
} from "../../types";

const TARGETS = [75, 80, 85] as const;

type LocalRecord = Record<string, "present" | "absent" | null>;

function subjectStatus(forecast: SubjectForecast | null): AttendanceStatus {
  if (forecast?.status === "danger") return "danger";
  if (forecast?.status === "borderline") return "borderline";
  return "safe";
}

function joinTodayClasses(
  forecast: TodayForecastResponse,
  subjects: SubjectAttendance[],
  semesterSubjects: SubjectForecast[],
  target: number,
  local: LocalRecord = {},
): TodayClass[] {
  return forecast.classes.map((c) => {
    const subj = subjects.find((s) => s.id === c.subject_id) ?? {
      id: c.subject_id,
      name: c.subject_name,
      code: c.is_lab ? "LAB" : "",
      attended: 0,
      total: 0,
      percentage: c.current_percentage,
      target,
      safeBunks: 0,
      status: "danger" as const,
    };
    const subjectForecast =
      semesterSubjects.find((s) => s.subject_id === c.subject_id) ?? null;

    // Local optimism wins while its key exists (a null value is an
    // explicit undo marker, NOT missing data — hence the hasOwn check
    // instead of ??). Entries are cleared only on failure revert or day
    // change, so corrections show immediately yet converge on the server.
    // Values are never invented — only tapped, confirmed, or undone states.
    const recordedStatus = Object.hasOwn(local, c.subject_id)
      ? local[c.subject_id]
      : (c.recorded_status ?? null);
    const canBunk =
      recordedStatus === "present"
        ? true
        : recordedStatus === "absent"
          ? false
          : c.can_bunk_today;

    return {
      id: `${c.subject_id}-${forecast.date}-${c.start_time}`,
      subject: {
        ...subj,
        name: c.subject_name,
        percentage: c.current_percentage,
        target,
        status: subjectForecast ? subjectStatus(subjectForecast) : subj.status,
      },
      time: c.start_time,
      endTime: c.end_time,
      room: c.room,
      canBunk,
      recordedStatus,
      afterSkipPercentage: c.after_skip_percentage,
      bunkReason: c.reason,
      belowTarget: c.below_target ?? subjectForecast?.below_target,
      forecast: subjectForecast,
    };
  });
}

const fetcherHome = () => fetchHome();

export function Dashboard() {
  const { user, setAttendanceTarget } = useAuth();
  const navigate = useNavigate();
  useDocumentTitle("Home");

  // Single request replaces the old 5-query fan-out (dashboard, today,
  // semester, upcoming, history-day:yesterday). Yesterday is folded into
  // pending_yesterday + yesterday_unmarked_count server-side.
  const homeQuery = useCachedQuery("home", fetcherHome);
  const home = homeQuery.data;

  const dash = useMemo(
    () => (home?.dashboard ? mapDashboardResponse(home.dashboard) : null),
    [home],
  );
  const today = home?.today ?? null;
  const semester = home?.semester ?? null;

  const todayISO = useTodayISO();
  const yesterdayISO = home?.yesterday_date ?? todayISO;
  const yesterdayUnmarked = home?.pending_yesterday
    ? (home?.yesterday_unmarked_count ?? 0)
    : 0;

  // One entry per in-flight subject: concurrent taps on different cards must
  // not clear each other's saving indicator or re-enable duplicate submits.
  const [recordingIds, setRecordingIds] = useState<Record<string, true>>({});
  // Subjects with an in-flight undo (DELETE). Separate from recordingIds
  // so the status line can say "Undoing…" instead of "Saving…".
  const [undoIds, setUndoIds] = useState<Record<string, true>>({});
  const [recordError, setRecordError] = useState<string | null>(null);
  // Last locally-known record per subject: set optimistically on tap,
  // kept after POST success, cleared on failure or day rollover. Server
  // data always takes precedence when present.
  const [localRecords, setLocalRecords] = useState<LocalRecord>({});
  const [pendingTarget, setPendingTarget] = useState<number | null>(null);
  const [savingTarget, setSavingTarget] = useState(false);
  const [targetError, setTargetError] = useState<string | null>(null);
  // Monotonic id per target-change attempt. Every state write that happens
  // after an `await` is gated on it, so a late-arriving older response can
  // never clobber a newer click (watchdog overlap / out-of-order settles).
  const targetReqIdRef = useRef(0);
  // Handle for the optimistic-state watchdog. Unlike the timer of a single
  // request, this one outlives the PATCH: it also covers the confirming
  // dashboard refetch, which is the real end of the optimistic phase.
  const targetWatchdogRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const pendingTargetRef = useRef<number | null>(null);
  const acknowledge = useTapFeedback();
  const {
    begin: beginAction,
    isCurrent: isActionCurrent,
    end: endAction,
    resetEpoch: resetActionEpoch,
  } = useActionGate();

  // Only block on the combined payload. Semester breakdown loads progressively
  // (it arrives in the same response, but rendering stays staged as before).
  const loading = homeQuery.loading;
  const error = homeQuery.error;

  const userName = user?.name ?? "";

  // Authoritative PLANNING target — the selector's own value:
  //   pending user choice > backend planning target > legacy `target` > auth
  // This is the user's goal. The phase floor lives in dash.statusTarget and
  // only drives the hero status / danger count — never the selector.
  const effectiveTarget =
    pendingTarget ??
    dash?.planningTarget ??
    dash?.target ??
    user?.attendance_target ??
    85;

  // Stale while the target save is in flight, the dashboard has not yet
  // come back with the chosen value, or the last refresh failed. Stale data
  // must never drive a "safe to bunk" verdict: the cards fall back to the
  // unknown tone and the banner below offers an explicit retry.
  const forecastStale =
    savingTarget || pendingTarget !== null || homeQuery.stale;

  // Optimistic target is held until the dashboard refetch CONFIRMS it.
  // Clearing it on PATCH success (the old behaviour) made effectiveTarget
  // fall back to the pre-save dash payload for the length of the refetch,
  // so the selector highlight snapped back to the old value — the click
  // looked like it had done nothing. The 8s watchdog below still releases
  // this state if a refetch never confirms (e.g. the server stored a
  // different value than requested).
  useEffect(() => {
    if (pendingTarget !== null && dash?.planningTarget === pendingTarget) {
      if (pendingTargetRef.current === pendingTarget) pendingTargetRef.current = null;
      setPendingTarget(null);
      setTargetError(null);
      if (targetWatchdogRef.current) {
        clearTimeout(targetWatchdogRef.current);
        targetWatchdogRef.current = null;
      }
    }
  }, [pendingTarget, dash?.planningTarget]);

  // Hero status, composed from the backend's exact per-subject goal flags.
  // `below_target` is computed in Python with exact fractions against the
  // planning goal; the UI never re-derives it from rounded percentages.
  // A subject above goal with no semester allowance left is "near" the goal:
  // it cannot absorb another absence, but it is not recovering.
  // During a rolling deploy an older backend may omit the flag; fall back to
  // its phase-status counts and label them as the phase requirement, never
  // as the user's goal.
  const dashSubjects = dash?.subjects ?? [];
  const hasBelowFlags = dashSubjects.some((s) => s.belowTarget !== undefined);
  const belowGoalCount = hasBelowFlags
    ? dashSubjects.filter((s) => s.belowTarget).length
    : (dash?.dangerCount ?? 0);
  const nearGoalCount = hasBelowFlags
    ? dashSubjects.filter(
        (s) => s.total > 0 && !s.belowTarget && s.safeBunks === 0,
      ).length
    : dashSubjects.filter((s) => s.status === "borderline").length;
  const heroTarget = hasBelowFlags
    ? `your ${formatPct(effectiveTarget)}% goal`
    : `the ${formatPct(dash?.statusTarget ?? effectiveTarget)}% requirement`;
  const hasOverallData = Boolean(dash && dash.totalConducted > 0);
  const heroStatus =
    !dash || dashSubjects.length === 0 || !hasOverallData
      ? null
      : belowGoalCount > 0
        ? "danger"
        : nearGoalCount > 0
          ? "borderline"
          : "safe";

  // Optimism from a previous day must never leak into a new day. Do not
  // clear on the FIRST arrival of today's date: a tap can land between the
  // card rendering and this effect running, and clearing then would erase
  // the optimistic mark while its request is still in flight.
  const todayDate = today?.date;
  const prevTodayDateRef = useRef<string | undefined>(undefined);
  useEffect(() => {
    if (
      prevTodayDateRef.current !== undefined &&
      prevTodayDateRef.current !== todayDate
    ) {
      setLocalRecords({});
      setRecordingIds({});
      setUndoIds({});
      resetActionEpoch();
    }
    prevTodayDateRef.current = todayDate;
  }, [todayDate, resetActionEpoch]);

  // NOTE: arrivals deliberately do NOT clear local optimism. The local
  // value always equals the latest tap and server data only lags it, so
  // wiping on arrival would flash stale states (e.g. a confirmed save
  // reverting when its own refetch returns older data). Revert happens
  // only on failure; day changes remount this screen.

  const semesterSubjects = useMemo(() => semester?.subjects ?? [], [semester]);

  // Single memo keyed on the effective target — previously this was
  // computed twice per render (once with dash.target, once with the
  // effective target), producing a fresh array identity every render.
  const displayTodayClasses = useMemo(() => {
    if (!today || !dash) return [];
    return joinTodayClasses(today, dash.subjects, semesterSubjects, effectiveTarget, localRecords);
  }, [today, dash, semesterSubjects, effectiveTarget, localRecords]);

  const animatedOverall = useAnimatedNumber(dash?.overallPercentage ?? 0);
  const markedToday = displayTodayClasses.filter((c) => c.recordedStatus !== null).length;
  const remainingToMark = Math.max(0, displayTodayClasses.length - markedToday);
  const verdictCounts = useMemo(() => {
    const counts = { safe: 0, attend: 0, recovering: 0, unknown: 0 };
    for (const c of displayTodayClasses) {
      if (c.recordedStatus !== null) continue;
      const tone = verdictToneFor(c, forecastStale);
      if (tone === "safe") counts.safe += 1;
      else if (tone === "danger") counts.attend += 1;
      else if (tone === "warn") counts.recovering += 1;
      else counts.unknown += 1;
    }
    return counts;
  }, [displayTodayClasses, forecastStale]);

  const todaySummary = useMemo(() => {
    if (forecastStale) return "Updating forecast…";
    if (remainingToMark === 0) return "All marked";
    const parts: string[] = [];
    if (verdictCounts.safe > 0) parts.push(`${verdictCounts.safe} safe`);
    if (verdictCounts.attend > 0) parts.push(`${verdictCounts.attend} attend`);
    if (verdictCounts.recovering > 0) parts.push(`${verdictCounts.recovering} recovering`);
    if (verdictCounts.unknown > 0) parts.push(`${verdictCounts.unknown} unmarked`);
    return parts.join(" · ");
  }, [remainingToMark, verdictCounts, forecastStale]);
  const remainingSemester =
    semester?.overall?.total_remaining ??
    semesterSubjects.reduce((sum, s) => sum + s.remaining_classes, 0);

  const handleTargetChange = useCallback(
    async (target: number) => {
      if (
        !dash ||
        (target === (pendingTargetRef.current ?? effectiveTarget) && !targetError)
      ) {
        return;
      }
      const previousTarget = user?.attendance_target ?? effectiveTarget;
      // Acknowledge the tap now; the PATCH/refetch only reconciles the
      // forecast. A failure is shown explicitly below.
      acknowledge("neutral");
      // Every state write below that happens after an `await` is gated on
      // this id: a late-arriving older response must never clobber the
      // state belonging to a newer click.
      const reqId = ++targetReqIdRef.current;
      pendingTargetRef.current = target;
      setPendingTarget(target);
      setSavingTarget(true);
      setTargetError(null);
      // Watchdog: if neither the PATCH nor the refetch that confirms it
      // settles, drop the optimistic state so the selector and stale
      // indicator cannot get stuck. It deliberately outlives the PATCH (it
      // is NOT cleared in `finally`) because that refetch is the other half
      // of the optimistic phase. Gated on reqId so an older attempt's timer
      // cannot release a newer attempt's state.
      if (targetWatchdogRef.current) clearTimeout(targetWatchdogRef.current);
      const watchdog = setTimeout(() => {
        if (targetReqIdRef.current !== reqId) return;
        // The PATCH may have succeeded while the confirming refetch never
        // landed. Keep the optimistic target and the stale guard in place:
        // showing the old target's "safe to miss" verdicts would be worse
        // than an explicit retryable error.
        setTargetError("Couldn't refresh the forecast. Try again.");
      }, 8000);
      targetWatchdogRef.current = watchdog;

      try {
        await patchUser({ attendance_target: target });
        if (targetReqIdRef.current === reqId) {
          setAttendanceTarget(target);
          // Invalidate all caches that depend on attendance_target
          invalidateCache("home");
          invalidateCache("user-profile");
          // NOTE: pendingTarget is deliberately NOT cleared here — the
          // effect above releases it once the home refetch returns the
          // new target, so the optimistic highlight never snaps back to the
          // pre-save payload. Single refetch replaces the old 4-query fan-out.
          void homeQuery.refetch();
        }
      } catch {
        // Failure clears the optimistic highlight immediately — and with it
        // the watchdog, since there is no refetch left to confirm anything.
        if (targetReqIdRef.current === reqId) {
          clearTimeout(watchdog);
          targetWatchdogRef.current = null;
          setAttendanceTarget(previousTarget);
          setTargetError("Failed to save target. Please try again.");
          if (pendingTargetRef.current === target) pendingTargetRef.current = null;
          setPendingTarget(null);
        }
      } finally {
        if (targetReqIdRef.current === reqId) {
          setSavingTarget(false);
        }
      }
    },
    [dash, user?.attendance_target, effectiveTarget, acknowledge, setAttendanceTarget, homeQuery, targetError],
  );

  const handleRecord = useCallback(
    async (subjectId: string, status: "present" | "absent") => {
      if (!today) return;
      // Synchronous gate: a same-tick double tap cannot start a second
      // write before React renders the disabled state.
      const token = beginAction(`${today.date}:${subjectId}`);
      if (!token) return;
      // Acknowledge the tap in the same interaction cycle. This is not a
      // success signal: the card flips optimistically and stays marked
      // "Saving…" until the server confirms.
      acknowledge(status);
      setLocalRecords((prev) => ({ ...prev, [subjectId]: status }));
      setRecordingIds((prev) => ({ ...prev, [subjectId]: true }));
      setRecordError(null);

      try {
        await recordAttendance(subjectId, today.date, status);
        // Every view that derives from attendance is now stale: refresh the
        // combined home payload, not the old fan-out.
        invalidateCache("home");
        invalidateCache("user-profile");
        if (isActionCurrent(token)) void homeQuery.refetch();
      } catch (err) {
        console.error("Failed to record attendance:", err);
        if (isActionCurrent(token)) {
          setLocalRecords((prev) => {
            const next = { ...prev };
            delete next[subjectId];
            return next;
          });
          setRecordError(attendanceErrorMessage(err, "save"));
          // Resync: the server may hold a record this failed tap didn't
          // create (e.g. an earlier success whose refetch never landed).
          homeQuery.refetch();
        }
      } finally {
        if (isActionCurrent(token)) {
          setRecordingIds((prev) => {
            const next = { ...prev };
            delete next[subjectId];
            return next;
          });
        }
        endAction(token);
      }
    },
    [today, acknowledge, beginAction, isActionCurrent, endAction, homeQuery],
  );

  const handleUndo = useCallback(
    async (subjectId: string) => {
      if (!today) return;
      // Effective status = the latest local tap if one exists (a just-tapped
      // mark may not be on the server yet), otherwise the server's value.
      // A failed DELETE leaves either untouched, so reverting is just
      // dropping local state.
      const prevStatus = Object.hasOwn(localRecords, subjectId)
        ? localRecords[subjectId]
        : (today.classes.find((c) => c.subject_id === subjectId)?.recorded_status ?? null);
      if (!prevStatus) return;
      const token = beginAction(`${today.date}:${subjectId}`);
      if (!token) return;
      acknowledge("neutral");
      // Optimistic unmark: null-valued key (see hasOwn merge above).
      setLocalRecords((prev) => ({ ...prev, [subjectId]: null }));
      setUndoIds((prev) => ({ ...prev, [subjectId]: true }));
      setRecordingIds((prev) => ({ ...prev, [subjectId]: true }));
      setRecordError(null);

      try {
        await deleteAttendance(subjectId, today.date);
        invalidateCache("home");
        invalidateCache("user-profile");
        if (isActionCurrent(token)) void homeQuery.refetch();
      } catch (err) {
        console.error("Failed to undo attendance:", err);
        if (isActionCurrent(token)) {
          setLocalRecords((prev) => {
            const next = { ...prev };
            delete next[subjectId];
            return next;
          });
          setRecordError(attendanceErrorMessage(err, "undo"));
          homeQuery.refetch();
        }
      } finally {
        if (isActionCurrent(token)) {
          setUndoIds((prev) => {
            const next = { ...prev };
            delete next[subjectId];
            return next;
          });
          setRecordingIds((prev) => {
            const next = { ...prev };
            delete next[subjectId];
            return next;
          });
        }
        endAction(token);
      }
    },
    [today, acknowledge, beginAction, isActionCurrent, endAction, localRecords, homeQuery],
  );

  if (loading && !dash) {
    // Skeleton reserves the layout of the real content so first paint
    // doesn't shift when data arrives.
    return (
      <div aria-busy="true" aria-label="Loading dashboard" data-testid="dashboard-skeleton">
        <div className="px-4 pt-5 pb-4">
          <div className="h-3 w-28 rounded bg-surface-elevated animate-pulse mb-2" />
          <div className="h-7 w-40 rounded bg-surface-elevated animate-pulse" />
        </div>
        <section className="px-4 mb-5">
          <div className="nb-card-static px-4 py-4">
            <div className="h-3 w-32 rounded bg-surface-elevated animate-pulse mb-2" />
            <div className="h-11 w-28 rounded bg-surface-elevated animate-pulse mb-4" />
            <div className="h-2 w-full rounded bg-surface-elevated animate-pulse mb-4" />
            <div className="grid grid-cols-3 gap-2">
              {[0, 1, 2].map((i) => (
                <div key={i} className="h-11 rounded-xl bg-surface-elevated animate-pulse" />
              ))}
            </div>
          </div>
        </section>
        <section className="px-4 mb-5">
          <div className="h-3 w-14 rounded bg-surface-elevated animate-pulse mb-3" />
          <div className="flex flex-col gap-2">
            {[0, 1].map((i) => (
              <div key={i} className="nb-card-static px-4 py-4">
                <div className="h-4 w-2/3 rounded bg-surface-elevated animate-pulse mb-3" />
                <div className="h-3 w-1/3 rounded bg-surface-elevated animate-pulse" />
              </div>
            ))}
          </div>
        </section>
      </div>
    );
  }

  if (error && !dash) {
    return (
      <div className="px-4 pt-12">
        <div className="nb-card-static px-5 py-10 text-center">
          <p className="text-[15px] font-semibold text-danger mb-2">
            Something went wrong
          </p>
          <p className="text-[13px] text-ink-muted mb-5">
            {error}
          </p>
          <button
            onClick={() => window.location.reload()}
            className="nb-btn nb-focusable nb-btn-primary px-6 text-[13px]"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  if (!dash || !today) return null;

  const showAsHoliday = today.is_holiday || today.is_blackout;

  return (
    <div>
      <Header
        userName={userName}
        section={today.section}
        batch={today.batch ?? ""}
      />

      {homeQuery.stale && (
        <section className="px-4 mb-4" aria-label="Stale data">
          <div
            role="status"
            className="nb-card-static px-4 py-3 flex items-center justify-between gap-3"
          >
            <span className="min-w-0">
              <span className="text-[12px] font-semibold text-warn block leading-tight">
                Showing last known data
              </span>
              <span className="text-[11px] text-ink-faint">
                Live attendance couldn&apos;t be refreshed, so bunk verdicts are paused.
              </span>
            </span>
            <button
              type="button"
              onClick={() => homeQuery.refetch()}
              className="nb-btn nb-focusable nb-btn-primary px-4 text-[12px] flex-shrink-0"
            >
              Retry
            </button>
          </div>
        </section>
      )}

      {/* Attendance overview */}
      <section className="px-4 mb-5">
        <div className="nb-card-static px-4 py-4">
          <div className={cn("transition-opacity duration-200", forecastStale && "opacity-60")}>
            <div className="flex items-start justify-between gap-3">
              <div className="min-w-0">
                <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-[0.1em] mb-1">
                  Overall attendance
                </div>
                <div className="flex items-baseline gap-1">
                  <span className="font-display text-[46px] font-semibold tracking-[-0.035em] leading-none text-ink tabular-nums">
                    {hasOverallData ? formatPct(animatedOverall) : "—"}
                  </span>
                  {hasOverallData && (
                    <span className="text-[22px] font-semibold text-ink-muted">%</span>
                  )}
                </div>
                {heroStatus ? (
                  <p
                    className={cn(
                      "text-[12px] font-medium mt-1.5 tabular-nums",
                      heroStatus === "danger"
                        ? "text-danger"
                        : heroStatus === "borderline"
                          ? "text-warn"
                          : "text-safe",
                    )}
                  >
                    {heroStatus === "danger"
                      ? `${belowGoalCount} subject${belowGoalCount === 1 ? "" : "s"} below ${heroTarget}`
                      : heroStatus === "borderline"
                        ? `${nearGoalCount} subject${nearGoalCount === 1 ? "" : "s"} near ${heroTarget}`
                        : `On track for ${heroTarget}`}
                  </p>
                ) : (
                  <p className="text-[12px] font-medium text-ink-faint mt-1.5">
                    No attendance recorded yet
                  </p>
                )}
              </div>
              <div className="text-right flex-shrink-0">
                <p className="text-[12px] font-medium text-ink-muted tabular-nums">
                  {dash.totalPresent}/{dash.totalConducted}
                </p>
                <p className="text-[11px] text-ink-faint mt-0.5 tabular-nums">
                  {remainingSemester} class{remainingSemester === 1 ? "" : "es"} left
                </p>
              </div>
            </div>

            <div className="mt-4">
              <div
                className="nb-progress"
                role="progressbar"
                aria-label="Overall attendance"
                aria-valuemin={0}
                aria-valuemax={100}
                aria-valuenow={hasOverallData ? Math.round(dash.overallPercentage) : undefined}
              >
                <div
                  className="nb-progress-fill"
                  style={{ width: `${hasOverallData ? Math.min(100, Math.max(0, dash.overallPercentage)) : 0}%` }}
                />
                <span
                  aria-hidden="true"
                  className="nb-progress-marker"
                  style={{ left: `${Math.min(100, Math.max(0, effectiveTarget))}%` }}
                />
              </div>
              <div className="mt-1.5 flex items-center justify-between text-[11px] text-ink-faint tabular-nums">
                <span>Attended</span>
                <span>Goal {formatPct(effectiveTarget)}%</span>
              </div>
            </div>
          </div>

          <div className="mt-4 border-t border-border-soft pt-3">
            <div className="flex items-center justify-between mb-2">
              <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-[0.1em]">
                Goal
              </div>
              {forecastStale && (
                <span role="status" className="nb-fade flex items-center gap-1.5 text-[11px] font-medium text-ink-faint">
                  <span className="h-1.5 w-1.5 rounded-full bg-ink-muted animate-pulse" />
                  Updating forecast…
                </span>
              )}
            </div>
            <div className="grid grid-cols-3 gap-2">
              {TARGETS.map((t) => (
                <button
                  key={t}
                  onClick={() => handleTargetChange(t)}
                  aria-pressed={effectiveTarget === t}
                  className={cn(
                    "nb-pressable nb-focusable min-h-11 rounded-xl border px-2 text-[13px] font-semibold tabular-nums",
                    effectiveTarget === t
                      ? "border-accent bg-accent text-accent-ink"
                      : "border-border bg-transparent text-ink-muted hover:border-ink-faint hover:text-ink",
                    savingTarget && effectiveTarget !== t ? "opacity-50" : "",
                  )}
                >
                  {t}%
                </button>
              ))}
            </div>
            <p className="text-[11px] font-medium text-ink-faint mt-2 tabular-nums">
              {dash.statusTarget !== dash.planningTarget
                ? `${dash.phaseName || "Phase"} requires ${formatPct(dash.statusTarget)}% · Your goal ${formatPct(effectiveTarget)}%`
                : `Your goal is ${formatPct(effectiveTarget)}%`}
            </p>
            {targetError && (
              <p role="alert" className="nb-fade text-[12px] font-medium text-danger mt-2">
                {targetError}
              </p>
            )}
          </div>
        </div>
      </section>

      {/* Complete yesterday — only when unmarked sessions exist. */}
      {yesterdayUnmarked > 0 && (
        <section className="px-4 mb-5" aria-label="Complete yesterday">
          <button
            type="button"
            onClick={() => navigate(`/history?date=${yesterdayISO}`)}
            className="nb-card-static nb-pressable nb-focusable w-full px-4 py-3 flex items-center justify-between gap-3 text-left"
          >
            <span className="min-w-0">
              <span className="text-[13px] font-semibold text-ink block leading-tight">
                Complete yesterday
              </span>
              <span className="text-[12px] text-ink-faint tabular-nums">
                {yesterdayUnmarked} class{yesterdayUnmarked === 1 ? "" : "es"} unmarked
              </span>
            </span>
            <ChevronRight size={18} className="text-ink-faint flex-shrink-0" aria-hidden="true" />
          </button>
        </section>
      )}

      {/* Today */}
      <section className="px-4 mb-5">
        <div className="flex items-baseline justify-between gap-3 mb-3 px-0.5">
          <h2 className="text-[11px] font-semibold text-ink-muted uppercase tracking-[0.1em]">
            Today
          </h2>
          {!showAsHoliday && displayTodayClasses.length > 0 && (
            <span className="text-[11px] font-medium text-ink-faint tabular-nums">
              {todaySummary}
            </span>
          )}
        </div>

        {recordError && (
          <p role="alert" className="nb-fade text-[12px] font-medium text-danger mb-2 px-0.5">
            {recordError}
          </p>
        )}

        {showAsHoliday ? (
          <div className="nb-card-static px-5 py-6 text-center">
            <p className="text-[15px] font-semibold text-ink mb-1">
              {today.is_blackout
                ? (today.blackout_title ?? "No classes today.")
                : "Holiday today."}
            </p>
            <p className="text-[13px] text-ink-faint">No classes scheduled.</p>
          </div>
        ) : displayTodayClasses.length === 0 ? (
          <div className="nb-card-static px-5 py-6 text-center">
            <p className="text-[15px] font-semibold text-ink mb-1">No classes today.</p>
            <p className="text-[13px] text-ink-faint">Enjoy your day off.</p>
          </div>
        ) : (
          <div className="flex flex-col gap-2">
            {displayTodayClasses.map((classItem, index) => (
              <TodayClassCard
                key={classItem.id}
                classItem={classItem}
                index={index}
                isRecording={recordingIds[classItem.subject.id] === true}
                undoing={undoIds[classItem.subject.id] === true}
                stale={forecastStale}
                onRecord={handleRecord}
                onUndo={handleUndo}
              />
            ))}
          </div>
        )}
      </section>

      {/* All subjects */}
      <SubjectsOverview
        subjects={semesterSubjects}
        updating={forecastStale}
        forecastKey={dash.planningTarget}
      />
    </div>
  );
}
