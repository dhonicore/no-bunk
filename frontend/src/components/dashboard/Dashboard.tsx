import { useState, useCallback, useMemo, useEffect, useRef } from "react";
import { useNavigate } from "react-router-dom";
import { ChevronRight } from "lucide-react";
import { useAuth } from "../../lib/auth";
import {
  fetchDashboard,
  fetchTodayForecast,
  fetchSemesterForecast,
  fetchUpcomingForecast,
  recordAttendance,
  deleteAttendance,
  patchUser,
} from "../../lib/api";
import { cn, useTodayISO, addDaysISO } from "../../lib/utils";
import { useDocumentTitle } from "../../lib/useDocumentTitle";
import { useSoundEnabled, playConfirm, primeAudio, vibrateTick } from "../../lib/sound";
import { useCachedQuery, invalidateCache } from "../../lib/useCachedQuery";
import { Header } from "./Header";
import { TodayClassCard } from "./TodayClassCard";
import { SubjectsOverview } from "./SubjectsOverview";
import { UpcomingSchedule } from "./UpcomingSchedule";
import type {
  SubjectAttendance,
  TodayClass,
  TodayForecastResponse,
} from "../../types";

const TARGETS = [75, 80, 85] as const;

type LocalRecord = Record<string, "present" | "absent" | null>;

function joinTodayClasses(
  forecast: TodayForecastResponse,
  subjects: SubjectAttendance[],
  target: number,
  local: LocalRecord = {},
): TodayClass[] {
  return forecast.classes.map((c, _i) => {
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
      subject: { ...subj, name: c.subject_name, percentage: c.current_percentage, target },
      time: c.start_time,
      endTime: c.end_time,
      room: c.room,
      canBunk,
      recordedStatus,
      afterSkipPercentage: c.after_skip_percentage,
      bunkReason: c.reason,
    };
  });
}

const fetcherDashboard = () => fetchDashboard();
const fetcherTodayForecast = () => fetchTodayForecast();
const fetcherSemesterForecast = () => fetchSemesterForecast();
const fetcherUpcomingForecast = () => fetchUpcomingForecast(7);

export function Dashboard() {
  const { user, setAttendanceTarget } = useAuth();
  const navigate = useNavigate();
  useDocumentTitle("Home");

  // Stable cache keys - invalidated explicitly on target change
  const dashQuery = useCachedQuery("dashboard", fetcherDashboard);
  const todayQuery = useCachedQuery("today-forecast", fetcherTodayForecast);
  const semesterQuery = useCachedQuery("semester-forecast", fetcherSemesterForecast);
  const upcomingQuery = useCachedQuery("upcoming-forecast", fetcherUpcomingForecast);

  // Yesterday's sessions, shared cache key with the History screen so the
  // detail view is warm when the student taps through. Silent on failure:
  // this nudge must never break the dashboard.
  const todayISO = useTodayISO();
  const yesterdayISO = addDaysISO(todayISO, -1);
  const yesterdayFetcher = useCallback(
    () => fetchTodayForecast(yesterdayISO),
    [yesterdayISO],
  );
  const yesterdayQuery = useCachedQuery(`history-day:${yesterdayISO}`, yesterdayFetcher);
  const yesterday = yesterdayQuery.data;
  const yesterdayUnmarked =
    yesterday &&
    !yesterday.is_holiday &&
    !yesterday.is_blackout &&
    yesterday.classes.length > 0
      ? yesterday.classes.filter((c) => c.recorded_status == null).length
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
  const [soundOn] = useSoundEnabled();

  const dash = dashQuery.data;
  const today = todayQuery.data;
  const semester = semesterQuery.data;
  const upcoming = upcomingQuery.data;

  // Only block on dashboard + today-forecast. Semester breakdown loads progressively.
  const loading = dashQuery.loading || todayQuery.loading;
  const error = dashQuery.error || todayQuery.error;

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

  // Stale while the target save is in flight or the dashboard has not yet
  // come back with the chosen value. That makes the dimmed numbers and the
  // "Updating forecast…" flag tell the truth: they stay up for exactly as
  // long as what is on screen still reflects the previous target.
  const forecastStale = savingTarget || pendingTarget !== null;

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
      if (targetWatchdogRef.current) {
        clearTimeout(targetWatchdogRef.current);
        targetWatchdogRef.current = null;
      }
    }
  }, [pendingTarget, dash?.planningTarget]);

  // Hero status, composed from backend-provided per-subject statuses only.
  // dangerCount is the backend's own count; borderline subjects are counted
  // the same way. No thresholds are re-implemented here: worst-of errs
  // toward attention, never toward false complacency.
  const borderlineCount = dash?.subjects.filter((s) => s.status === "borderline").length ?? 0;
  const heroStatus =
    !dash || dash.subjects.length === 0 || dash.totalConducted === 0
      ? null
      : dash.dangerCount > 0
        ? "danger"
        : borderlineCount > 0
          ? "borderline"
          : "safe";

  // Optimism from a previous day must never leak into a new day.
  const todayDate = today?.date;
  useEffect(() => {
    setLocalRecords({});
  }, [todayDate]);

  // NOTE: arrivals deliberately do NOT clear local optimism. The local
  // value always equals the latest tap and server data only lags it, so
  // wiping on arrival would flash stale states (e.g. a confirmed save
  // reverting when its own refetch returns older data). Revert happens
  // only on failure; day changes remount this screen.

  // Single memo keyed on the effective target — previously this was
  // computed twice per render (once with dash.target, once with the
  // effective target), producing a fresh array identity every render.
  const displayTodayClasses = useMemo(() => {
    if (!today || !dash) return [];
    return joinTodayClasses(today, dash.subjects, effectiveTarget, localRecords);
  }, [today, dash, effectiveTarget, localRecords]);

  const semesterSubjects = useMemo(() => semester?.subjects ?? [], [semester]);

  const handleTargetChange = useCallback(
    async (target: number) => {
      if (!dash || target === (pendingTargetRef.current ?? effectiveTarget)) return;
      const previousTarget = user?.attendance_target ?? effectiveTarget;
      if (soundOn) primeAudio();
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
        if (pendingTargetRef.current === target) pendingTargetRef.current = null;
        setPendingTarget(null);
        setSavingTarget(false);
      }, 8000);
      targetWatchdogRef.current = watchdog;

      try {
        await patchUser({ attendance_target: target });
        if (targetReqIdRef.current === reqId) {
          setAttendanceTarget(target);
          if (soundOn) {
            playConfirm();
            vibrateTick();
          }
          // Invalidate all caches that depend on attendance_target
          invalidateCache("dashboard");
          invalidateCache("today-forecast");
          invalidateCache("semester-forecast");
          invalidateCache("upcoming-forecast");
          invalidateCache("user-profile");
          // NOTE: pendingTarget is deliberately NOT cleared here — the
          // effect above releases it once the dashboard refetch returns the
          // new target, so the optimistic highlight never snaps back to the
          // pre-save payload. Dashboard refetch goes first (it owns every
          // number on screen); the other three wait for it so they cannot
          // compete with the one the user is watching.
          void dashQuery.refetch().finally(() => {
            if (targetReqIdRef.current !== reqId) return;
            void todayQuery.refetch();
            void semesterQuery.refetch();
            void upcomingQuery.refetch();
          });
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
    [dash, user?.attendance_target, effectiveTarget, soundOn, setAttendanceTarget, dashQuery, todayQuery, semesterQuery, upcomingQuery],
  );

  const handleRecord = useCallback(
    async (subjectId: string, status: "present" | "absent") => {
      if (!today) return;
      if (soundOn) primeAudio();
      // Acknowledge immediately: the card flips to the tapped state with
      // a "Saving…" marker. Confirmation (checkmark) only appears after
      // the POST succeeds; failure reverts to server state with an error.
      // The tapped card's buttons stay disabled while its request is in
      // flight, so duplicate submissions are impossible from the UI.
      setLocalRecords((prev) => ({ ...prev, [subjectId]: status }));
      setRecordingIds((prev) => ({ ...prev, [subjectId]: true }));
      setRecordError(null);

      try {
        await recordAttendance(subjectId, today.date, status);
        if (soundOn) {
          playConfirm();
          vibrateTick();
        }
        // Every view that derives from attendance is now stale: refresh the
        // whole set (as on target change), not just today + dashboard.
        invalidateCache("dashboard");
        invalidateCache("today-forecast");
        invalidateCache("semester-forecast");
        invalidateCache("upcoming-forecast");
        invalidateCache("user-profile");
        void dashQuery.refetch();
        void todayQuery.refetch();
        void semesterQuery.refetch();
        void upcomingQuery.refetch();
      } catch (err) {
        console.error("Failed to record attendance:", err);
        setLocalRecords((prev) => {
          const next = { ...prev };
          delete next[subjectId];
          return next;
        });
        setRecordError("Couldn't save attendance. Try again.");
        // Resync: the server may hold a record this failed tap didn't
        // create (e.g. an earlier success whose refetch never landed).
        dashQuery.refetch();
        todayQuery.refetch();
      } finally {
        setRecordingIds((prev) => {
          const next = { ...prev };
          delete next[subjectId];
          return next;
        });
      }
    },
    [today, soundOn, dashQuery, todayQuery, semesterQuery, upcomingQuery],
  );

  const handleUndo = useCallback(
    async (subjectId: string) => {
      if (!today || recordingIds[subjectId] === true) return;
      // Effective status = the latest local tap if one exists (a just-tapped
      // mark may not be on the server yet), otherwise the server's value.
      // A failed DELETE leaves either untouched, so reverting is just
      // dropping local state.
      const prevStatus = Object.hasOwn(localRecords, subjectId)
        ? localRecords[subjectId]
        : (today.classes.find((c) => c.subject_id === subjectId)?.recorded_status ?? null);
      if (!prevStatus) return;
      if (soundOn) primeAudio();
      // Optimistic unmark: null-valued key (see hasOwn merge above).
      setLocalRecords((prev) => ({ ...prev, [subjectId]: null }));
      setUndoIds((prev) => ({ ...prev, [subjectId]: true }));
      setRecordingIds((prev) => ({ ...prev, [subjectId]: true }));
      setRecordError(null);

      try {
        await deleteAttendance(subjectId, today.date);
        if (soundOn) {
          playConfirm();
          vibrateTick();
        }
        invalidateCache("dashboard");
        invalidateCache("today-forecast");
        invalidateCache("semester-forecast");
        invalidateCache("upcoming-forecast");
        invalidateCache("user-profile");
        void dashQuery.refetch();
        void todayQuery.refetch();
        void semesterQuery.refetch();
        void upcomingQuery.refetch();
      } catch (err) {
        console.error("Failed to undo attendance:", err);
        setLocalRecords((prev) => {
          const next = { ...prev };
          delete next[subjectId];
          return next;
        });
        setRecordError("Couldn't undo. Try again.");
        dashQuery.refetch();
        todayQuery.refetch();
      } finally {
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
    },
    [today, recordingIds, soundOn, localRecords, dashQuery, todayQuery, semesterQuery, upcomingQuery],
  );

  if (loading && !dash) {
    // Skeleton reserves the layout of the real content so first paint
    // doesn't shift when data arrives.
    return (
      <div aria-busy="true" aria-label="Loading dashboard" data-testid="dashboard-skeleton">
        <div className="px-5 pt-6 pb-5">
          <div className="h-3 w-20 rounded bg-surface-elevated animate-pulse mb-2" />
          <div className="h-7 w-40 rounded bg-surface-elevated animate-pulse" />
        </div>
        <section className="px-5 mb-5">
          <div className="nb-card-static px-5 py-4">
            <div className="h-3 w-32 rounded bg-surface-elevated animate-pulse mb-2" />
            <div className="h-11 w-28 rounded bg-surface-elevated animate-pulse mb-3" />
            <div className="flex gap-2 mb-3">
              {[0, 1, 2].map((i) => (
                <div key={i} className="flex-1 h-9 rounded-lg bg-surface-elevated animate-pulse" />
              ))}
            </div>
            <div className="h-3 w-full rounded bg-surface-elevated animate-pulse" />
          </div>
        </section>
        <section className="px-5 mb-5">
          <div className="h-3 w-14 rounded bg-surface-elevated animate-pulse mb-3" />
          <div className="flex flex-col gap-2">
            {[0, 1].map((i) => (
              <div key={i} className="nb-card-static px-5 py-4">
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
      <div className="px-5 pt-12">
        <div className="nb-card-static px-5 py-10 text-center">
          <p className="text-[15px] font-semibold text-danger mb-2">
            Something went wrong
          </p>
          <p className="text-[13px] text-ink-muted mb-5">
            {error}
          </p>
          <button
            onClick={() => window.location.reload()}
            className="nb-btn nb-focusable nb-btn-primary py-2.5 px-6 text-[13px]"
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

      {/* Attendance overview */}
      <section className="px-5 mb-5">
        <div className="nb-card-static px-5 py-4">
          <div className={cn("mb-3 transition-opacity duration-200", forecastStale && "opacity-60")}>
            <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
              Overall attendance
            </div>
            <div className="flex items-baseline gap-1">
              <span className="font-display text-[44px] font-bold tracking-[-0.03em] leading-none text-ink tabular-nums">
                {dash.overallPercentage}
              </span>
              <span className="text-[24px] font-semibold text-ink-muted">%</span>
            </div>
            {heroStatus && (
              <div
                className={cn(
                  "text-[13px] font-semibold mt-1 tabular-nums",
                  heroStatus === "danger"
                    ? "text-danger"
                    : heroStatus === "borderline"
                      ? "text-warn"
                      : "text-safe",
                )}
              >
                {heroStatus === "danger"
                  ? `${dash.dangerCount} below target`
                  : heroStatus === "borderline"
                    ? `On target · ${borderlineCount} borderline`
                    : "On track"}
              </div>
            )}
          </div>

          {/* Target selector */}
          <div className="mb-3">
            <div className="flex items-center justify-between mb-2">
              <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider">
                Target
              </div>
              {forecastStale && (
                <span role="status" className="nb-fade flex items-center gap-1.5 text-[11px] font-medium text-ink-faint">
                  <span className="h-1.5 w-1.5 rounded-full bg-ink-muted animate-pulse" />
                  Updating forecast…
                </span>
              )}
            </div>
            {/* Two labels when a phase floor differs from the user goal:
                the phase drives eligibility, the goal drives planning. */}
            <p className="text-[11px] font-medium text-ink-faint mb-2 tabular-nums">
              {dash.statusTarget !== dash.planningTarget
                ? `${dash.phaseName || "Phase"} requires ${dash.statusTarget}% · Your goal: ${effectiveTarget}%`
                : `Target: ${effectiveTarget}%`}
            </p>
            <div className="flex gap-2">
              {TARGETS.map((t) => (
                <button
                  key={t}
                  onClick={() => handleTargetChange(t)}
                  aria-pressed={effectiveTarget === t}
                  className={cn(
                    "nb-pressable nb-focusable flex-1 py-2 text-[13px] font-semibold rounded-lg",
                    effectiveTarget === t
                      ? "bg-ink text-bg"
                      : "bg-transparent border border-border text-ink-muted hover:text-ink hover:border-ink-muted",
                    savingTarget && effectiveTarget !== t ? "opacity-50" : "",
                  )}
                >
                  {t}%
                </button>
              ))}
            </div>
            {targetError && (
              <p role="alert" className="nb-fade text-[12px] font-medium text-danger mt-2">
                {targetError}
              </p>
            )}
          </div>

          {/* Stats */}
          <div className={cn("flex items-center justify-between text-[13px] pt-3 border-t border-border-soft transition-opacity duration-200", forecastStale && "opacity-60")}>
            <span className="text-ink-muted tabular-nums">
              {dash.totalPresent}/{dash.totalConducted} attended
            </span>
            {semesterSubjects.length > 0 && (
              <span className="text-ink-faint tabular-nums">
                {semesterSubjects.reduce((a, s) => a + s.remaining_classes, 0)} remaining this semester
              </span>
            )}
          </div>
        </div>
      </section>

      {/* Complete yesterday — only when unmarked sessions exist. */}
      {yesterdayUnmarked > 0 && (
        <section className="px-5 mb-5" aria-label="Complete yesterday">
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
      <section className="px-5 mb-5">
        <h2 className="text-[11px] font-semibold text-ink-muted uppercase tracking-wider mb-3 px-0.5">
          Today
        </h2>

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

      {/* Upcoming */}
      <UpcomingSchedule days={upcoming?.days ?? null} />
    </div>
  );
}
