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
  /** Exact backend comparison of current attendance against the user goal. */
  belowTarget?: boolean;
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
  /** Backend-computed after-skip % for THIS next class (P/(C+1)). */
  afterSkipPercentage: number;
  /** Backend-computed reason for the verdict. */
  bunkReason: string;
  /** Exact backend comparison of current attendance against the goal. */
  belowTarget?: boolean;
  /** Semester forecast for this subject, when available. */
  forecast?: SubjectForecast | null;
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
  /** Phase floor — drives eligibility (status / danger_count). */
  status_target?: number;
  /** Raw user attendance_target — drives planning numbers. */
  planning_target?: number;
  phase: {
    name: string;
    start_date: string;
    end_date: string;
    target_pct: number;
  };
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
    status_target?: number;
    planning_target?: number;
    below_target?: boolean;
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

// ── Forecast types (backend owns all math) ───────────────────

export interface SubjectForecast {
  subject_id: string;
  name: string;
  is_lab: boolean;
  present: number;
  conducted: number;
  current_percentage: number;
  status: string;
  /** Phase floor this `status` was computed against. */
  status_target?: number;
  /** User goal these planning numbers were computed against. */
  planning_target?: number;
  has_data: boolean;
  remaining_classes: number;
  max_future_absences: number;
  required_remaining_attendance: number;
  attainable: boolean;
  best_final_percentage: number;
  worst_final_percentage: number;
  final_percentage_if_using_budget: number;
  can_bunk_today: boolean;
  after_skip_percentage: number;
  /** Exact backend comparison of current attendance against the goal. */
  below_target?: boolean;
  next_class: {
    date: string;
    start_time: string;
    end_time: string;
    room: string;
  } | null;
}

export interface SemesterForecastResponse {
  target: number;
  status_target?: number;
  planning_target?: number;
  phase: {
    name: string;
    start_date: string;
    end_date: string;
    target_pct: number;
  };
  semester: { id: string; start_date: string; end_date: string };
  as_of: string;
  subjects: SubjectForecast[];
  overall: {
    total_present: number;
    total_conducted: number;
    overall_percentage: number;
    total_remaining: number;
    max_future_absences: number;
    required_remaining_attendance: number;
    attainable: boolean;
    best_final_percentage: number;
    worst_final_percentage: number;
    final_percentage_if_using_budget: number;
    status_target?: number;
    planning_target?: number;
  };
}

export interface TodayForecastClass {
  subject_id: string;
  subject_name: string;
  is_lab: boolean;
  start_time: string;
  end_time: string;
  room: string;
  batch: string | null;
  recorded_status: "present" | "absent" | null;
  current_percentage: number;
  after_skip_percentage: number;
  can_bunk_today: boolean;
  /** Exact backend comparison of current attendance against the goal. */
  below_target?: boolean;
  reason: string;
}

export interface TodayForecastResponse {
  date: string;
  section: string;
  batch: string | null;
  is_holiday: boolean;
  is_blackout: boolean;
  blackout_title: string | null;
  effective_day: string | null;
  is_override: boolean;
  target: number;
  /** Phase floor for this date (eligibility). */
  status_target?: number;
  /** User goal these verdicts were computed against (planning). */
  planning_target?: number;
  classes: TodayForecastClass[];
}

// ── Timetable types (same backend data as the schedule engine) ──

export interface WeekTimetableDay {
  day_of_week: number;
  day_name: string;
  is_holiday: boolean;
  is_override: boolean;
  effective_day: string | null;
  classes: Array<{
    subject_id: string;
    subject_name: string;
    is_lab: boolean;
    start_time: string;
    end_time: string;
    room: string;
    batch: string | null;
    attendance_bearing: boolean;
  }>;
}

export interface WeekTimetableResponse {
  section: string;
  batch: string | null;
  semester_start: string;
  semester_end: string;
  days: WeekTimetableDay[];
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

// ── Attendance baselines (coverage cutoff for History edits) ──

export interface AttendanceBaseline {
  id: string;
  user_id: string;
  subject_id: string;
  conducted: number;
  present: number;
  /** Last date covered by this aggregate baseline (inclusive). */
  as_of_date: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  subjects?: { name: string | null; is_lab: boolean };
  /**
   * Canonical backend edit boundary. The frontend must not re-derive the
   * legacy NULL / created_at / timezone rules.
   * - none: no restriction
   * - inclusive: dates <= edit_cutoff covered
   * - before_created: dates < edit_cutoff covered
   * - blocked: no editable dates
   */
  edit_mode?: "none" | "inclusive" | "before_created" | "blocked";
  edit_cutoff?: string | null;
  /** First editable date; null for mode none or blocked. */
  editable_from?: string | null;
}

export interface BaselinesResponse {
  baselines: AttendanceBaseline[];
}

// ── Batched upcoming forecast (single-request replacement for 7× /forecast/today) ──

export interface UpcomingForecastResponse {
  days: TodayForecastResponse[];
}
