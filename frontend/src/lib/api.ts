/**
 * API client for NoBunk V2 backend.
 *
 * All HTTP calls and backend→frontend type mapping live here.
 * No attendance math in TypeScript — the backend owns all calculations.
 */

import type {
  SubjectAttendance,
  AttendanceStatus,
  DashboardResponse,
  TodayScheduleResponse,
  ScheduledCountsResponse,
  SemesterForecastResponse,
  TodayForecastResponse,
  WeekTimetableResponse,
  UpcomingResponse,
  UpcomingForecastResponse,
} from "../types";
import { getAccessToken } from "./auth";

// ── Config ────────────────────────────────────────────────────

// Use relative URLs in dev (Vite proxy forwards /api → localhost:8000).
// In production, set VITE_API_BASE to the backend URL.
const API_BASE = import.meta.env.VITE_API_BASE ?? (import.meta.env.PROD ? "https://nobunk-v2.onrender.com" : "");

// Backend error bodies can contain internal details (DB errors, tracebacks,
// hostnames). Never surface them in the UI or in logs — map the HTTP status to
// fixed, generic copy instead. The status is kept so callers can branch on it.
const STATUS_MESSAGES: Record<number, string> = {
  400: "Please check your input and try again.",
  401: "Your session has expired. Please sign in again.",
  403: "You do not have permission to perform this action.",
  404: "The requested information could not be found.",
  409: "This change conflicts with existing data. Please refresh and try again.",
  429: "Too many requests. Please wait a moment and try again.",
  500: "Something went wrong on our end. Please try again later.",
  502: "The service is temporarily unavailable. Please try again later.",
  503: "The service is temporarily unavailable. Please try again later.",
  504: "The request timed out. Please try again later.",
};

function genericMessage(status: number): string {
  return (
    STATUS_MESSAGES[status] ??
    "The request could not be completed. Please try again."
  );
}

export class ApiError extends Error {
  status: number;
  // `_body` is accepted for backwards compatibility but intentionally ignored.
  constructor(status: number, _body?: string) {
    super(`API ${status}: ${genericMessage(status)}`);
    this.name = "ApiError";
    this.status = status;
  }
}

async function apiFetch<T>(path: string, init?: RequestInit): Promise<T> {
  const token = getAccessToken();
  const headers: Record<string, string> = {
    ...((init?.headers as Record<string, string>) ?? {}),
  };
  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const res = await fetch(`${API_BASE}${path}`, { ...init, headers });
  if (!res.ok) {
    // Deliberately do not read res.text(): raw backend bodies are untrusted
    // and must never reach the UI or console.
    throw new ApiError(res.status);
  }
  return res.json();
}

// ── Mapping: backend → frontend ───────────────────────────────

function mapStatus(backend: string): AttendanceStatus {
  if (backend === "danger") return "danger";
  if (backend === "borderline") return "borderline";
  return "safe";
}

function mapSubjectSubject(raw: Record<string, unknown>): SubjectAttendance {
  return {
    id: String(raw.subject_id ?? raw.id ?? ""),
    name: String(raw.name ?? ""),
    code: String(raw.is_lab ? "LAB" : ""),
    attended: Number(raw.total_present ?? 0),
    total: Number(raw.total_conducted ?? 0),
    percentage: Number(raw.percentage ?? 0),
    target: Number(raw.planning_target ?? 0), // user goal; status lives on the dashboard
    safeBunks: Number(raw.can_bunk ?? 0),
    status: mapStatus(String(raw.status ?? "danger")),
  };
}

// ── Public API ────────────────────────────────────────────────

export interface DashboardData {
  overallPercentage: number;
  totalConducted: number;
  totalPresent: number;
  totalBunksLeft: number;
  dangerCount: number;
  totalSubjects: number;
  /** User goal — also the selector's value (kept as `target` for compat). */
  target: number;
  /** Phase floor — drives hero status / danger_count (eligibility). */
  statusTarget: number;
  /** User goal — drives "can miss" / "attend X" (planning). */
  planningTarget: number;
  /** Active phase name for the label, e.g. "IAT 1". */
  phaseName: string;
  subjects: SubjectAttendance[];
  userName: string;
  section: string;
  batch: string;
}

export interface TodayScheduleData {
  date: string;
  section: string;
  batch: string | null;
  isHoliday: boolean;
  classes: Array<{
    subjectName: string;
    subjectId: string;
    isLab: boolean;
    startTime: string;
    endTime: string;
    room: string;
    batch: string | null;
  }>;
}

export interface TodayRecord {
  subject_id: string;
  status: string;
  date: string;
}

export async function fetchDashboard(): Promise<DashboardData> {
  const raw = await apiFetch<DashboardResponse & { subjects?: Record<string, unknown>[] }>(
    `/api/dashboard`
  );

  const subjects = (raw.subjects ?? []).map(mapSubjectSubject);

  return {
    overallPercentage: Number(raw.overall_percentage ?? 0),
    totalConducted: Number(raw.total_conducted ?? 0),
    totalPresent: Number(raw.total_present ?? 0),
    totalBunksLeft: Number(raw.total_bunks_left ?? 0),
    dangerCount: Number(raw.danger_count ?? 0),
    totalSubjects: Number(raw.total_subjects ?? 0),
    target: Number(raw.target ?? 85),
    statusTarget: Number(raw.status_target ?? raw.phase?.target_pct ?? 85),
    planningTarget: Number(raw.planning_target ?? raw.target ?? 85),
    phaseName: String(raw.phase?.name ?? ""),
    subjects,
    userName: "",
    section: "",
    batch: "",
  };
}

export async function fetchTodaySchedule(date?: string): Promise<TodayScheduleData> {
  const qs = date ? `?target_date=${date}` : "";
  const raw = await apiFetch<TodayScheduleResponse>(`/api/timetable/today${qs}`);

  return {
    date: String(raw.date ?? ""),
    section: String(raw.section ?? ""),
    batch: raw.batch ?? null,
    isHoliday: Boolean(raw.is_holiday),
    classes: (raw.classes ?? []).map((c) => ({
      subjectName: String(c.subject_name ?? ""),
      subjectId: String(c.subject_id ?? ""),
      isLab: Boolean(c.is_lab),
      startTime: String(c.start_time ?? ""),
      endTime: String(c.end_time ?? ""),
      room: String(c.room ?? ""),
      batch: c.batch ?? null,
    })),
  };
}

// ── Forecast API (single engine verdicts; no math in TypeScript) ──

export async function fetchSemesterForecast(): Promise<SemesterForecastResponse> {
  return apiFetch<SemesterForecastResponse>(`/api/forecast/semester`);
}

export async function fetchTodayForecast(date?: string): Promise<TodayForecastResponse> {
  const qs = date ? `?target_date=${date}` : "";
  return apiFetch<TodayForecastResponse>(`/api/forecast/today${qs}`);
}

// ── Timetable API (same backend data as the schedule engine) ──

export async function fetchWeekTimetable(): Promise<WeekTimetableResponse> {
  return apiFetch<WeekTimetableResponse>(`/api/timetable/week`);
}

export async function fetchTodayRecords(date: string): Promise<TodayRecord[]> {
  const raw = await apiFetch<{ date: string; records: TodayRecord[] }>(
    `/api/attendance/records/today?target_date=${date}`
  );
  return raw.records ?? [];
}

export async function recordAttendance(
  subjectId: string,
  date: string,
  status: "present" | "absent"
): Promise<void> {
  await apiFetch(`/api/attendance/record`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      subject_id: subjectId,
      date,
      status,
    }),
  });
}

export interface DeleteAttendanceResult {
  message: string;
  deleted: boolean;
}

/**
 * Delete one attendance record (undo a mark). Idempotent: deleting a
 * non-existent record succeeds with deleted=false, so retries are safe.
 * Scoped to the authenticated user server-side (query filter + RLS).
 */
export async function deleteAttendance(
  subjectId: string,
  date: string,
): Promise<DeleteAttendanceResult> {
  const params = new URLSearchParams({ subject_id: subjectId, date });
  return apiFetch<DeleteAttendanceResult>(
    `/api/attendance/record?${params.toString()}`,
    { method: "DELETE" },
  );
}

// ── Onboarding API ─────────────────────────────────────────

/** Persist the chosen cohort before counts/baselines are calculated. */
export async function setCohort(
  section: string,
  batch: string | null
): Promise<{ section: string; batch: string | null }> {
  return apiFetch("/api/onboarding/cohort", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ section, batch }),
  });
}

export async function fetchScheduledCounts(): Promise<ScheduledCountsResponse> {
  return apiFetch<ScheduledCountsResponse>("/api/onboarding/scheduled-counts");
}

export async function patchUser(
  data: {
    name?: string;
    section?: string;
    batch?: string;
    attendance_target?: number;
    onboarded?: boolean;
  }
): Promise<void> {
  await apiFetch(`/api/users/me`, {
    method: "PATCH",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export async function setBaselines(
  baselines: Array<{ subject_id: string; conducted: number; present: number }>
): Promise<void> {
  await apiFetch(`/api/attendance/baseline`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ baselines }),
  });
}

// ── Upcoming API ─────────────────────────────────────────

export async function fetchUpcoming(semesterId: string): Promise<UpcomingResponse> {
  return apiFetch<UpcomingResponse>(`/api/upcoming/${semesterId}`);
}

// ── Batched upcoming forecast (single request, replaces 7× fetchTodayForecast) ──

export async function fetchUpcomingForecast(days: number = 7): Promise<UpcomingForecastResponse> {
  return apiFetch<UpcomingForecastResponse>(`/api/forecast/upcoming?days=${days}`);
}

// ── User profile API ──────────────────────────────────────

export interface UserProfileData {
  name: string;
  email: string;
  section: string;
  batch: string;
  attendance_target: number;
}

export async function fetchUserProfile(): Promise<UserProfileData> {
  const raw = await apiFetch<Record<string, unknown>>(`/api/users/me`);
  return {
    name: String(raw.name ?? ""),
    email: String(raw.email ?? ""),
    section: String(raw.section ?? ""),
    batch: String(raw.batch ?? ""),
    attendance_target: Number(raw.attendance_target ?? 85),
  };
}
