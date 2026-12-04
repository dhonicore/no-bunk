import type { TodayClass } from "../types";

export type VerdictTone = "safe" | "warn" | "danger" | "muted";

/**
 * Single source of truth for a today-class decision tone. The values it
 * compares (belowTarget, forecast.has_data) come from the backend; this
 * function only maps them to a visual category. It never computes
 * attendance percentages.
 */
export function verdictToneFor(classItem: TodayClass): VerdictTone {
  const hasData =
    (classItem.forecast?.has_data ?? false) || classItem.subject.total > 0;
  if (!hasData) return "muted";
  const recovering =
    classItem.belowTarget ?? classItem.forecast?.below_target ?? false;
  if (recovering) return "warn";
  return classItem.canBunk ? "safe" : "danger";
}
