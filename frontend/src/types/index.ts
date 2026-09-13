export type AttendanceStatus = "safe" | "danger" | "borderline";

export interface SubjectAttendance {
  id: string;
  name: string;
  code: string;
  attended: number;
  total: number;
  percentage: number;
  target: number;
  safeBunks: number;
  status: AttendanceStatus;
}

export interface TodayClass {
  id: string;
  subject: SubjectAttendance;
  time: string;
  endTime: string;
  room: string;
  canBunk: boolean;
  /** null = not yet recorded, "present" | "absent" = already marked today */
  recordedStatus: "present" | "absent" | null;
}

export interface Event {
  id: string;
  title: string;
  date: string;
  type: "exam" | "holiday" | "event" | "deadline";
}

export interface UserProfile {
  name: string;
  section: string;
  batch: string;
  target: number;
}

// ── Raw backend response shapes (for type safety on fetches) ──

export interface DashboardResponse {
  overall_percentage: number;
  total_conducted: number;
  total_present: number;
  total_bunks_left: number;
  danger_count: number;
  total_subjects: number;
  target: number;
  subjects: Array<{
    subject_id: string;
    name: string;
    is_lab: boolean;
    total_conducted: number;
    total_present: number;
    percentage: number;
    status: string;
    can_bunk: number;
    needs: number;
  }>;
}

export interface TodayScheduleResponse {
  date: string;
  section: string;
  batch: string | null;
  classes: Array<{
    subject_name: string;
    subject_id: string;
    is_lab: boolean;
    start_time: string;
    end_time: string;
    room: string;
    batch: string | null;
  }>;
  is_holiday: boolean;
}

// ── Onboarding types ─────────────────────────────────────────

export interface ScheduledSubject {
  subject_id: string;
  name: string;
  is_lab: boolean;
  scheduled_count: number;
}

export interface ScheduledCountsResponse {
  semester_start: string;
  today: string;
  subjects: ScheduledSubject[];
}

// ── Upcoming types ─────────────────────────────────────────

export interface UpcomingItem {
  date: string;
  title: string;
  type: "holiday" | "event" | "exam";
  end_date?: string;
}

export interface UpcomingResponse {
  items: UpcomingItem[];
}
