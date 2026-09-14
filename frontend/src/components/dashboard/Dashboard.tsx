import { useState, useEffect, useCallback } from "react";
import { useAuth } from "../../lib/auth";
import {
  fetchDashboard,
  fetchTodayForecast,
  fetchSemesterForecast,
  recordAttendance,
  type DashboardData,
} from "../../lib/api";
import { Header } from "./Header";
import { TodayClasses } from "./TodayClasses";
import { SemesterSection } from "./SemesterSection";
import { UpcomingSchedule } from "./UpcomingSchedule";
import { BottomNav } from "./BottomNav";
import type {
  SubjectAttendance,
  SubjectForecast,
  TodayClass,
  TodayForecastResponse,
} from "../../types";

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

    // Verdict comes from the backend engine (P/(C+1) vs target).
    // An already-recorded "present" keeps the safe styling; an
    // "absent" keeps the danger styling — same as before.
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

  const loadData = useCallback(async () => {
    try {
      const [dash, today, semester] = await Promise.all([
        fetchDashboard(),
        fetchTodayForecast(),
        fetchSemesterForecast(),
      ]);

      dash.userName = user?.name ?? "";
      dash.section = today.section;
      dash.batch = today.batch ?? "";

      const todayClasses = joinTodayClasses(today, dash.subjects, dash.target);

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

  const handleRecord = useCallback(
    async (subjectId: string, status: "present" | "absent") => {
      if (state.phase !== "ready") return;
      setRecordingId(subjectId);

      try {
        await recordAttendance(subjectId, state.todayForecast.date, status);
        // Refresh dashboard + records
        await loadData();
      } catch (err) {
        // Show error inline — don't crash the page
        console.error("Failed to record attendance:", err);
      } finally {
        setRecordingId(null);
      }
    },
    [state, loadData]
  );

  if (state.phase === "loading") {
    return (
      <div className="min-h-dvh bg-bg pb-16">
        <div className="px-4 py-3 flex items-center justify-between border-b-2 border-border bg-surface">
          <span className="font-display text-[13px] font-bold uppercase tracking-[0.18em]">
            NoBunk
          </span>
        </div>
        <div className="px-4 pt-16 text-center">
          <div className="font-display text-[14px] font-bold text-ink-faint animate-pulse">
            Loading...
          </div>
        </div>
      </div>
    );
  }

  if (state.phase === "error") {
    return (
      <div className="min-h-dvh bg-bg pb-16">
        <div className="px-4 py-3 flex items-center justify-between border-b-2 border-border bg-surface">
          <span className="font-display text-[13px] font-bold uppercase tracking-[0.18em]">
            NoBunk
          </span>
        </div>
        <div className="px-4 pt-12">
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="font-display text-[15px] font-bold text-danger mb-2">
              Something went wrong
            </p>
            <p className="font-body text-[13px] text-ink-muted mb-4">
              {state.message}
            </p>
            <button
              onClick={() => window.location.reload()}
              className="nb-btn nb-btn-primary py-2.5 px-6 text-[12px]"
            >
              Retry
            </button>
          </div>
        </div>
      </div>
    );
  }

  const { dashboard, todayClasses, todayForecast, semesterSubjects, semesterTarget } = state;

  const showAsHoliday = todayForecast.is_holiday || todayForecast.is_blackout;

  return (
    <div className="min-h-dvh bg-bg pb-16">
      {/* Branding */}
      <div className="px-4 py-3 flex items-center justify-between border-b-2 border-border bg-surface">
        <span className="font-display text-[13px] font-bold uppercase tracking-[0.18em]">
          NoBunk
        </span>
      </div>

      <Header
        userName={dashboard.userName}
        section={dashboard.section}
        batch={dashboard.batch}
      />

      {/* Overall stats */}
      <section className="px-4 mb-5">
        <div className="nb-card-static px-5 py-4">
          <div className="flex items-baseline justify-between">
            <div>
              <div className="font-display text-[11px] font-bold uppercase tracking-[0.12em] text-ink-faint">
                Overall
              </div>
              <div className="font-display text-[38px] font-bold tracking-[-0.04em] leading-none text-ink mt-1">
                {dashboard.overallPercentage}
                <span className="text-[24px]">%</span>
              </div>
            </div>
            <div className="text-right">
              <div className="font-display text-[12px] font-bold text-ink-muted">
                Target {dashboard.target}%
              </div>
              <div className="font-body text-[12px] text-ink-faint mt-0.5">
                {dashboard.totalPresent}/{dashboard.totalConducted} attended
              </div>
            </div>
          </div>
          {dashboard.totalBunksLeft > 0 && (
            <div className="mt-3 pt-3 border-t-2 border-border-soft">
              <span className="font-display text-[12px] font-bold text-safe">
                {dashboard.totalBunksLeft} bunk{dashboard.totalBunksLeft !== 1 ? "s" : ""} available across all subjects
              </span>
            </div>
          )}
          {dashboard.dangerCount > 0 && (
            <div className="mt-2">
              <span className="font-display text-[12px] font-bold text-danger">
                {dashboard.dangerCount} subject{dashboard.dangerCount !== 1 ? "s" : ""} below target
              </span>
            </div>
          )}
        </div>
      </section>

      <TodayClasses
        classes={todayClasses}
        isHoliday={showAsHoliday}
        holidayLabel={
          todayForecast.is_blackout
            ? (todayForecast.blackout_title ?? "No classes today.")
            : undefined
        }
        loading={false}
        recordingId={recordingId}
        onRecord={handleRecord}
      />
      <SemesterSection subjects={semesterSubjects} target={semesterTarget} />
      <UpcomingSchedule />
      <BottomNav />
    </div>
  );
}
