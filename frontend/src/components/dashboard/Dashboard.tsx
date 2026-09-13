import { useState, useEffect, useCallback } from "react";
import { useAuth } from "../../lib/auth";
import {
  fetchDashboard,
  fetchTodaySchedule,
  fetchTodayRecords,
  recordAttendance,
  type DashboardData,
  type TodayScheduleData,
  type TodayRecord,
} from "../../lib/api";
import { Header } from "./Header";
import { TodayClasses } from "./TodayClasses";
import { UpcomingEvents } from "./UpcomingEvents";
import { BottomNav } from "./BottomNav";
import type { SubjectAttendance, TodayClass } from "../../types";

function joinTodayClasses(
  schedule: TodayScheduleData,
  subjects: SubjectAttendance[],
  target: number,
  records: TodayRecord[]
): TodayClass[] {
  const recordMap = new Map(records.map((r) => [r.subject_id, r.status]));

  return schedule.classes.map((c, i) => {
    const subj = subjects.find((s) => s.id === c.subjectId) ?? {
      id: c.subjectId,
      name: c.subjectName,
      code: c.isLab ? "LAB" : "",
      attended: 0,
      total: 0,
      percentage: 0,
      target,
      safeBunks: 0,
      status: "danger" as const,
    };

    const recStatus = recordMap.get(c.subjectId);
    const recordedStatus: "present" | "absent" | null =
      recStatus === "present" ? "present" : recStatus === "absent" ? "absent" : null;

    return {
      id: `${schedule.date}-${i}`,
      subject: { ...subj, name: c.subjectName },
      time: c.startTime,
      endTime: c.endTime,
      room: c.room,
      canBunk: recordedStatus === "present" || (recordedStatus === null && subj.safeBunks > 0),
      recordedStatus,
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
      isHoliday: boolean;
      scheduleDate: string;
    };

export function Dashboard() {
  const { user } = useAuth();

  const [state, setState] = useState<DashboardState>({ phase: "loading" });
  const [recordingId, setRecordingId] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    try {
      const [dash, schedule] = await Promise.all([
        fetchDashboard(),
        fetchTodaySchedule(),
      ]);

      dash.userName = user?.name ?? "";
      dash.section = "";
      dash.batch = "";

      // Fetch today's records
      let records: TodayRecord[] = [];
      if (schedule.date) {
        try {
          records = await fetchTodayRecords(schedule.date);
        } catch {
          // Records endpoint may not exist yet; treat as no records
        }
      }

      const todayClasses = joinTodayClasses(schedule, dash.subjects, dash.target, records);

      setState({
        phase: "ready",
        dashboard: dash,
        todayClasses,
        isHoliday: schedule.isHoliday,
        scheduleDate: schedule.date,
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
        await recordAttendance(subjectId, state.scheduleDate, status);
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

  const { dashboard, todayClasses, isHoliday } = state;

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
        isHoliday={isHoliday}
        loading={false}
        recordingId={recordingId}
        onRecord={handleRecord}
      />
      <UpcomingEvents />
      <BottomNav />
    </div>
  );
}
