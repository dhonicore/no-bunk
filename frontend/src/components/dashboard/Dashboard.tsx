import { useState, useEffect, useCallback } from "react";
import { useAuth } from "../../lib/auth";
import {
  fetchDashboard,
  fetchTodayForecast,
  fetchSemesterForecast,
  fetchUserProfile,
  recordAttendance,
  patchUser,
  type DashboardData,
} from "../../lib/api";
import { cn } from "../../lib/utils";
import { Header } from "./Header";
import { TodayClassCard } from "./TodayClassCard";
import { SubjectsOverview } from "./SubjectsOverview";
import { UpcomingSchedule } from "./UpcomingSchedule";
import type {
  SubjectAttendance,
  SubjectForecast,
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

type DashboardState =
  | { phase: "loading" }
  | { phase: "error"; message: string }
  | {
      phase: "ready";
      dashboard: DashboardData;
      todayClasses: TodayClass[];
      todayForecast: TodayForecastResponse;
      semesterSubjects: SubjectForecast[];
      semesterTarget: number;
    };

export function Dashboard() {
  const { user } = useAuth();
  const [state, setState] = useState<DashboardState>({ phase: "loading" });
  const [recordingId, setRecordingId] = useState<string | null>(null);
  const [currentTarget, setCurrentTarget] = useState<number>(85);

  const loadData = useCallback(async () => {
    try {
      const [dash, today, semester, profile] = await Promise.all([
        fetchDashboard(),
        fetchTodayForecast(),
        fetchSemesterForecast(),
        fetchUserProfile().catch(() => null),
      ]);

      const userTarget = profile?.attendance_target ?? dash.target;

      dash.userName = user?.name ?? "";
      dash.section = today.section;
      dash.batch = today.batch ?? "";

      const todayClasses = joinTodayClasses(today, dash.subjects, userTarget);

      setCurrentTarget(userTarget);

      setState({
        phase: "ready",
        dashboard: dash,
        todayClasses,
        todayForecast: today,
        semesterSubjects: semester.subjects,
        semesterTarget: semester.target,
      });
    } catch (err) {
      setState({
        phase: "error",
        message: err instanceof Error ? err.message : "Failed to load dashboard",
      });
    }
  }, [user?.name]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const handleTargetChange = useCallback(
    async (target: number) => {
      if (state.phase !== "ready" || target === currentTarget) return;
      setCurrentTarget(target);

      const todayClasses = joinTodayClasses(
        state.todayForecast,
        state.dashboard.subjects,
        target
      );
      setState((s) =>
        s.phase === "ready" ? { ...s, todayClasses } : s
      );

      try {
        await patchUser({ attendance_target: target });
      } catch {
        setCurrentTarget(state.dashboard.target);
        const todayClasses = joinTodayClasses(
          state.todayForecast,
          state.dashboard.subjects,
          state.dashboard.target
        );
        setState((s) =>
          s.phase === "ready" ? { ...s, todayClasses } : s
        );
      }
    },
    [state, currentTarget]
  );

  const handleRecord = useCallback(
    async (subjectId: string, status: "present" | "absent") => {
      if (state.phase !== "ready") return;
      setRecordingId(subjectId);

      try {
        await recordAttendance(subjectId, state.todayForecast.date, status);
        await loadData();
      } catch (err) {
        console.error("Failed to record attendance:", err);
      } finally {
        setRecordingId(null);
      }
    },
    [state, loadData]
  );

  if (state.phase === "loading") {
    return (
      <div className="px-5 pt-16 text-center">
        <div className="text-[14px] font-medium text-ink-faint animate-pulse">
          Loading...
        </div>
      </div>
    );
  }

  if (state.phase === "error") {
    return (
      <div className="px-5 pt-12">
        <div className="nb-card-static px-5 py-10 text-center">
          <p className="text-[15px] font-semibold text-danger mb-2">
            Something went wrong
          </p>
          <p className="text-[13px] text-ink-muted mb-5">
            {state.message}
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

  const { dashboard, todayClasses, todayForecast, semesterSubjects } = state;
  const showAsHoliday = todayForecast.is_holiday || todayForecast.is_blackout;

  return (
    <div>
      <Header
        userName={dashboard.userName}
        section={dashboard.section}
        batch={dashboard.batch}
      />

      {/* Attendance overview */}
      <section className="px-5 mb-6">
        <div className="nb-card-static px-5 py-5">
          <div className="mb-4">
            <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
              Attendance
            </div>
            <div className="flex items-baseline gap-1">
              <span className="text-[48px] font-bold tracking-[-0.03em] leading-none text-ink">
                {dashboard.overallPercentage}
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
                    currentTarget === t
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
              {dashboard.totalPresent}/{dashboard.totalConducted} attended
            </span>
            <span className="text-ink-faint">
              {semesterSubjects.reduce((a, s) => a + s.remaining_classes, 0)} classes left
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
              {todayForecast.is_blackout
                ? (todayForecast.blackout_title ?? "No classes today.")
                : "Holiday today."}
            </p>
            <p className="text-[13px] text-ink-faint">No classes scheduled.</p>
          </div>
        ) : todayClasses.length === 0 ? (
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="text-[15px] font-semibold text-ink mb-1">No classes today.</p>
            <p className="text-[13px] text-ink-faint">Enjoy your day off.</p>
          </div>
        ) : (
          <div className="flex flex-col gap-2.5">
            {todayClasses.map((classItem, index) => (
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

      {/* Subjects */}
      <SubjectsOverview subjects={semesterSubjects} target={currentTarget} />

      {/* Upcoming */}
      <UpcomingSchedule />
    </div>
  );
}


