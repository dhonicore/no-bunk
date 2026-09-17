import { useState, useCallback, useMemo } from "react";
import { useAuth } from "../../lib/auth";
import {
  fetchDashboard,
  fetchTodayForecast,
  fetchSemesterForecast,
  fetchUpcomingForecast,
  recordAttendance,
  patchUser,
} from "../../lib/api";
import { cn } from "../../lib/utils";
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

function joinTodayClasses(
  forecast: TodayForecastResponse,
  subjects: SubjectAttendance[],
  target: number
): TodayClass[] {
  return forecast.classes.map((c, i) => {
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

    const recordedStatus = c.recorded_status;
    const canBunk =
      recordedStatus === "present"
        ? true
        : recordedStatus === "absent"
          ? false
          : c.can_bunk_today;

    return {
      id: `${forecast.date}-${i}`,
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
  const { user } = useAuth();

  const dashQuery = useCachedQuery("dashboard", fetcherDashboard);
  const todayQuery = useCachedQuery("today-forecast", fetcherTodayForecast);
  const semesterQuery = useCachedQuery("semester-forecast", fetcherSemesterForecast);
  const upcomingQuery = useCachedQuery("upcoming-forecast", fetcherUpcomingForecast);

  const [recordingId, setRecordingId] = useState<string | null>(null);
  const [currentTarget, setCurrentTarget] = useState<number>(85);

  const dash = dashQuery.data;
  const today = todayQuery.data;
  const semester = semesterQuery.data;
  const upcoming = upcomingQuery.data;

  const loading = dashQuery.loading || todayQuery.loading || semesterQuery.loading;
  const error = dashQuery.error || todayQuery.error || semesterQuery.error;

  const userName = user?.name ?? "";

  const todayClasses = useMemo(() => {
    if (!today || !dash) return [];
    const target = dash.target;
    return joinTodayClasses(today, dash.subjects, target);
  }, [today, dash]);

  const semesterSubjects = useMemo(() => semester?.subjects ?? [], [semester]);

  const handleTargetChange = useCallback(
    async (target: number) => {
      if (!dash || target === currentTarget) return;
      setCurrentTarget(target);

      try {
        await patchUser({ attendance_target: target });
      } catch {
        setCurrentTarget(dash.target);
      }
    },
    [dash, currentTarget],
  );

  const handleRecord = useCallback(
    async (subjectId: string, status: "present" | "absent") => {
      if (!today) return;
      setRecordingId(subjectId);

      try {
        await recordAttendance(subjectId, today.date, status);
        invalidateCache("dashboard");
        invalidateCache("today-forecast");
        dashQuery.refetch();
        todayQuery.refetch();
      } catch (err) {
        console.error("Failed to record attendance:", err);
      } finally {
        setRecordingId(null);
      }
    },
    [today, dashQuery, todayQuery],
  );

  if (loading && !dash) {
    return (
      <div className="px-5 pt-16 text-center">
        <div className="text-[14px] font-medium text-ink-faint animate-pulse">
          Loading...
        </div>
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
            className="nb-btn nb-btn-primary py-2.5 px-6 text-[13px]"
          >
            Retry
          </button>
        </div>
      </div>
    );
  }

  if (!dash || !today || !semester) return null;

  const effectiveTarget = currentTarget;
  const displayTodayClasses = todayClasses.length > 0
    ? joinTodayClasses(today, dash.subjects, effectiveTarget)
    : todayClasses;

  const showAsHoliday = today.is_holiday || today.is_blackout;

  return (
    <div>
      <Header
        userName={userName}
        section={today.section}
        batch={today.batch ?? ""}
      />

      {/* Attendance overview */}
      <section className="px-5 mb-6">
        <div className="nb-card-static px-5 py-5">
          <div className="mb-4">
            <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
              Overall attendance
            </div>
            <div className="flex items-baseline gap-1">
              <span className="text-[48px] font-bold tracking-[-0.03em] leading-none text-ink">
                {dash.overallPercentage}
              </span>
              <span className="text-[28px] font-semibold text-ink-muted">%</span>
            </div>
          </div>

          {/* Target selector */}
          <div className="mb-4">
            <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-2">
              Target
            </div>
            <div className="flex gap-2">
              {TARGETS.map((t) => (
                <button
                  key={t}
                  onClick={() => handleTargetChange(t)}
                  className={cn(
                    "flex-1 py-2 text-[13px] font-semibold rounded-lg transition-all duration-150",
                    effectiveTarget === t
                      ? "bg-ink text-bg"
                      : "bg-surface-elevated text-ink-faint hover:text-ink"
                  )}
                >
                  {t}%
                </button>
              ))}
            </div>
          </div>

          {/* Stats */}
          <div className="flex items-center justify-between text-[13px]">
            <span className="text-ink-muted">
              {dash.totalPresent}/{dash.totalConducted} attended
            </span>
            <span className="text-ink-faint">
              {semesterSubjects.reduce((a, s) => a + s.remaining_classes, 0)} classes remaining this semester
            </span>
          </div>
        </div>
      </section>

      {/* Today */}
      <section className="px-5 mb-6">
        <h2 className="text-[13px] font-semibold text-ink-muted mb-3 px-0.5">
          Today
        </h2>

        {showAsHoliday ? (
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="text-[15px] font-semibold text-ink mb-1">
              {today.is_blackout
                ? (today.blackout_title ?? "No classes today.")
                : "Holiday today."}
            </p>
            <p className="text-[13px] text-ink-faint">No classes scheduled.</p>
          </div>
        ) : displayTodayClasses.length === 0 ? (
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="text-[15px] font-semibold text-ink mb-1">No classes today.</p>
            <p className="text-[13px] text-ink-faint">Enjoy your day off.</p>
          </div>
        ) : (
          <div className="flex flex-col gap-2.5">
            {displayTodayClasses.map((classItem, index) => (
              <TodayClassCard
                key={classItem.id}
                classItem={classItem}
                index={index}
                isRecording={recordingId === classItem.subject.id}
                onRecord={handleRecord}
              />
            ))}
          </div>
        )}
      </section>

      {/* All subjects */}
      <SubjectsOverview subjects={semesterSubjects} />

      {/* Upcoming */}
      <UpcomingSchedule days={upcoming?.days ?? null} />
    </div>
  );
}
