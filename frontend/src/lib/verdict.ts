import type { TodayClass } from "../types";

export type VerdictTone = "safe" | "warn" | "danger" | "muted";

/**
 * Single source of truth for a today-class decision tone. The values it
 * compares (belowTarget, forecast.has_data) come from the backend; this
 * function only maps them to a visual category. It never computes
 * attendance percentages.
 *
 * `stale` is true while the displayed forecast belongs to a previous goal.
 * `belowKnown` is false when an older backend omitted the exact flag. In
 * both cases the tone is muted: the UI must not imply "safe to miss" from
 * data it cannot confirm.
 */
export function verdictToneFor(
  classItem: TodayClass,
  stale = false,
): VerdictTone {
  if (stale) return "muted";
  const hasData =
    (classItem.forecast?.has_data ?? false) || classItem.subject.total > 0;
  if (!hasData) return "muted";
  const belowKnown =
    typeof classItem.belowTarget === "boolean" ||
    typeof classItem.forecast?.below_target === "boolean";
  if (!belowKnown) return "muted";
  const recovering =
    typeof classItem.belowTarget === "boolean"
      ? classItem.belowTarget
      : classItem.forecast!.below_target === true;
  if (recovering) return "warn";
  return classItem.canBunk ? "safe" : "danger";
}
