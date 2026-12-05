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
  ScheduledCountsResponse,
  SemesterForecastResponse,
  TodayForecastResponse,
  WeekTimetableResponse,
  UpcomingForecastResponse,
  BaselinesResponse,
} from "../types";
import { getAccessToken } from "./auth";

// ── Config ────────────────────────────────────────────────────

// Use relative URLs in dev (Vite proxy forwards /api → localhost:8000).
// In production, set VITE_API_BASE to the backend URL.
const API_BASE = import.meta.env.VITE_API_BASE ?? (import.meta.env.PROD ? "https://nobunk-v2.onrender.com" : "");

// Bounded client deadline. The backend's own request budget is 20 s; the
// browser gives up slightly earlier so the UI can show an actionable error
// instead of waiting for a platform gateway timeout.
const API_TIMEOUT_MS = Number(import.meta.env.VITE_API_TIMEOUT_MS ?? 15000);
const GET_RETRY_ATTEMPTS = 3;
const RETRY_BASE_MS = 300;
const RETRY_MAX_MS = 5000;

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

export interface ApiErrorOptions {
  /** The write may have committed even though no usable response arrived. */
  ambiguous?: boolean;
  /** Server-requested delay before a retry, in milliseconds. */
  retryAfterMs?: number;
  /** Correlation ID from the response, safe to show to support. */
  requestId?: string | null;
}

export class ApiError extends Error {
  status: number;
  ambiguous: boolean;
  retryAfterMs: number | null;
  requestId: string | null;
  // `_body` is accepted for backwards compatibility but intentionally ignored.
  constructor(status: number, options?: string | ApiErrorOptions) {
    super(`API ${status}: ${genericMessage(status)}`);
    this.name = "ApiError";
    this.status = status;
    const opts = typeof options === "object" && options !== null ? options : {};
    this.ambiguous = opts.ambiguous === true;
    this.retryAfterMs = opts.retryAfterMs ?? null;
    this.requestId = opts.requestId ?? null;
  }
}

function isMutation(init?: RequestInit): boolean {
  const method = (init?.method ?? "GET").toUpperCase();
  return method !== "GET" && method !== "HEAD";
}

function isRetryableStatus(status: number): boolean {
  return status === 408 || status === 429 || status === 502 || status === 503 || status === 504;
}

function isAmbiguousStatus(status: number): boolean {
  // A gateway/upstream failure or a 5xx can arrive after the write committed.
  // 4xx responses are definite rejections and are never ambiguous.
  return status === 408 || status >= 500;
}

function retryAfterMs(res: Response): number | null {
  const raw = res.headers.get("Retry-After");
  if (!raw) return null;
  const seconds = Number(raw);
  if (Number.isFinite(seconds) && seconds >= 0) {
    return Math.min(RETRY_MAX_MS, seconds * 1000);
  }
  const date = Date.parse(raw);
  if (Number.isFinite(date)) {
    return Math.min(RETRY_MAX_MS, Math.max(0, date - Date.now()));
  }
  return null;
}

function backoffMs(attempt: number): number {
  const base = Math.min(RETRY_MAX_MS, RETRY_BASE_MS * Math.pow(2, attempt));
  // Full jitter: avoids synchronized retries from many tabs.
  return base + Math.floor(Math.random() * RETRY_BASE_MS);
}

function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}

async function fetchWithTimeout(
  url: string,
  init: RequestInit,
  timeoutMs: number,
): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  const external = init.signal;
  const onExternalAbort = () => controller.abort();
  if (external) {
    if (external.aborted) controller.abort();
    else external.addEventListener("abort", onExternalAbort, { once: true });
  }
  try {
    return await fetch(url, { ...init, signal: controller.signal });
  } finally {
    clearTimeout(timer);
    external?.removeEventListener("abort", onExternalAbort);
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

  const mutation = isMutation(init);
  const maxAttempts = mutation ? 1 : GET_RETRY_ATTEMPTS;
  let lastError: unknown = null;

  for (let attempt = 0; attempt < maxAttempts; attempt += 1) {
    let res: Response;
    try {
      res = await fetchWithTimeout(
        `${API_BASE}${path}`,
        { ...init, headers },
        API_TIMEOUT_MS,
      );
    } catch (err) {
      lastError = err;
      if (mutation) {
        // The request may have reached the server before the deadline or
        // connection failure. Never replay a write; let the caller reconcile.
        throw new ApiError(0, { ambiguous: true });
      }
      if (attempt + 1 < maxAttempts) {
        await sleep(backoffMs(attempt));
        continue;
      }
      throw new ApiError(0);
    }

    if (res.ok) {
      return res.json();
    }

    const retryAfter = retryAfterMs(res);
    if (!mutation && isRetryableStatus(res.status) && attempt + 1 < maxAttempts) {
      await sleep(retryAfter ?? backoffMs(attempt));
      continue;
    }

    // Deliberately do not read res.text(): raw backend bodies are untrusted
    // and must never reach the UI or console.
    throw new ApiError(res.status, {
      ambiguous: mutation && isAmbiguousStatus(res.status),
      retryAfterMs: retryAfter ?? undefined,
      requestId: res.headers.get("X-Request-ID"),
    });
  }

  // Unreachable for GET (the loop either returns or throws), but keeps the
  // type checker honest.
  throw lastError instanceof ApiError ? lastError : new ApiError(0);
}

/**
 * Actionable copy for attendance mutation failures. The API client keeps
 * the HTTP status but deliberately discards the untrusted response body;
 * this maps the status to a message the student can act on.
 */
export function attendanceErrorMessage(
  err: unknown,
  action: "save" | "undo",
): string {
  if (err instanceof ApiError) {
    let message: string;
    if (err.ambiguous) {
      message = "We couldn't confirm that change. Refreshing the latest state…";
    } else {
      switch (err.status) {
        case 400:
          message = "This day can't be edited. Refresh and try again.";
          break;
        case 401:
          message = "Your session has expired. Please sign in again.";
          break;
        case 403:
          message = "You don't have permission to edit this day.";
          break;
        case 404:
          message = "This class or day no longer exists. Refresh and try again.";
          break;
        case 409:
          message = "This record changed elsewhere. Refresh and try again.";
          break;
        case 429:
          message = "Too many requests. Wait a moment and try again.";
          break;
        case 500:
          message = "Something went wrong on our end. Try again.";
          break;
        case 502:
        case 504:
          message = "The service is temporarily unavailable. Try again.";
          break;
        case 503:
          message = "Attendance is temporarily unavailable. Try again.";
          break;
        default:
          message = action === "undo"
            ? "Couldn't undo. Try again."
            : "Couldn't save attendance. Try again.";
      }
    }
    // The request ID is safe to show and lets support find the exact request.
    return err.requestId ? `${message} (ref: ${err.requestId})` : message;
  }
  return action === "undo"
    ? "Couldn't undo. Try again."
    : "Couldn't save attendance. Try again.";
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
    belowTarget:
      typeof raw.below_target === "boolean" ? raw.below_target : undefined,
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

export function mapDashboardResponse(
  raw: DashboardResponse & { subjects?: Record<string, unknown>[] },
): DashboardData {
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

export async function fetchDashboard(): Promise<DashboardData> {
  const raw = await apiFetch<DashboardResponse & { subjects?: Record<string, unknown>[] }>(
    `/api/dashboard`
  );
  return mapDashboardResponse(raw);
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

/** Per-subject baseline rows, including the coverage cutoff History uses. */
export async function fetchBaselines(): Promise<BaselinesResponse> {
  return apiFetch<BaselinesResponse>(`/api/attendance/baseline`);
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

// ── Batched upcoming forecast (single request, replaces 7× fetchTodayForecast) ──

export async function fetchUpcomingForecast(days: number = 7): Promise<UpcomingForecastResponse> {
  return apiFetch<UpcomingForecastResponse>(`/api/forecast/upcoming?days=${days}`);
}

// ── Combined home payload (1 request replaces the dashboard fan-out) ──

export interface HomeResponse {
  dashboard: DashboardResponse;
  today: TodayForecastResponse;
  semester: SemesterForecastResponse;
  upcoming: UpcomingForecastResponse;
  pending_yesterday: boolean;
  yesterday_unmarked_count: number;
  yesterday_date: string;
}

export async function fetchHome(): Promise<HomeResponse> {
  return apiFetch<HomeResponse>(`/api/home`);
}
