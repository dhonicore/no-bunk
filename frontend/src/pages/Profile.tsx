import { useState, useCallback } from "react";
import { useAuth } from "../lib/auth";
import { patchUser, fetchDashboard, fetchTodayForecast, fetchSemesterForecast, fetchUpcomingForecast } from "../lib/api";
import { cn } from "../lib/utils";
import { useSoundEnabled, playConfirm, primeAudio, vibrateTick } from "../lib/sound";
import { useTheme, type ThemeChoice } from "../lib/theme";
import { useDocumentTitle } from "../lib/useDocumentTitle";
import { invalidateCache } from "../lib/useCachedQuery";
import { useCachedQuery } from "../lib/useCachedQuery";

const TARGETS = [75, 80, 85] as const;

export function Profile() {
  useDocumentTitle("Profile");
  const { user, logout, setAttendanceTarget } = useAuth();
  const [loggingOut, setLoggingOut] = useState(false);
  const [savingTarget, setSavingTarget] = useState(false);
  const [pendingTarget, setPendingTarget] = useState<number | null>(null);
  const [targetError, setTargetError] = useState<string | null>(null);
  const [soundOn, setSoundOn] = useSoundEnabled();
  const { theme, setTheme } = useTheme();

  // Fetch queries needed for cache invalidation + refetch
  const dashQuery = useCachedQuery("dashboard", fetchDashboard);
  const todayQuery = useCachedQuery("today-forecast", fetchTodayForecast);
  const semesterQuery = useCachedQuery("semester-forecast", fetchSemesterForecast);
  const upcomingQuery = useCachedQuery("upcoming-forecast", fetchUpcomingForecast);

  const handleTargetChange = useCallback(
    async (target: number) => {
      // effectiveTarget is the user's goal (target_goal), fallback to attendance_target
      const effectiveTarget = pendingTarget ?? user?.target_goal ?? user?.attendance_target ?? 85;
      if (!user || savingTarget || target === effectiveTarget) return;
      if (soundOn) primeAudio();
      setPendingTarget(target);
      setSavingTarget(true);
      setTargetError(null);
      try {
        await patchUser({ attendance_target: target });
        setAttendanceTarget(target);
        if (soundOn) {
          playConfirm();
          vibrateTick();
        }
        // Invalidate exact cache keys
        invalidateCache("dashboard");
        invalidateCache("today-forecast");
        invalidateCache("semester-forecast");
        invalidateCache("upcoming-forecast");
        // Wait for refetches to complete before clearing pendingTarget
        await Promise.all([
          dashQuery.refetch(),
          todayQuery.refetch(),
          semesterQuery.refetch(),
          upcomingQuery.refetch(),
        ]);
        setPendingTarget(null);
      } catch {
        setTargetError("Failed to save target. Please try again.");
        // Revert to stored user preference
        setAttendanceTarget(user.attendance_target);
      } finally {
        setSavingTarget(false);
      }
    },
    [user, savingTarget, pendingTarget, soundOn, setAttendanceTarget, dashQuery, todayQuery, semesterQuery, upcomingQuery],
  );

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await logout();
    } catch {
      // logout always clears state
    }
  };

  if (!user) {
    return (
      <div className="px-5 pt-8 text-center">
        <div className="text-[14px] font-medium text-ink-faint animate-pulse">
          Loading profile...
        </div>
      </div>
    );
  }

  // effectiveTarget = goal (target_goal) with fallback
  const effectiveTarget = pendingTarget ?? user.target_goal ?? user.attendance_target ?? 85;

  return (
    <div className="px-5 pt-6">
      <h1 className="text-[28px] font-bold tracking-[-0.02em] leading-tight text-ink mb-5">
        Profile
      </h1>

      <div className="flex flex-col gap-2.5">
        {/* Name */}
        <div className="nb-card-static px-5 py-4">
          <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
            Name
          </div>
          <div className="text-[15px] font-semibold text-ink">
            {user.name || "Not set"}
          </div>
        </div>

        {/* Email */}
        <div className="nb-card-static px-5 py-4">
          <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
            Email
          </div>
          <div className="text-[15px] font-semibold text-ink break-all">
            {user.email || "Not set"}
          </div>
        </div>

        {/* Section & Batch */}
        <div className="nb-card-static px-5 py-4">
          <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
            Section & Batch
          </div>
          <div className="text-[15px] font-semibold text-ink">
            {user.section}
            {user.batch ? `-${user.batch}` : ""}
          </div>
        </div>

        {/* Target */}
        <div className="nb-card-static px-5 py-4">
          <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-3">
            Attendance Target
          </div>
          {user.target_floor !== user.target_goal && (
            <p className="text-[11px] font-medium text-warn mb-2">
              Minimum: {user.target_floor}% (phase floor)
            </p>
          )}
          <div className="flex gap-2">
            {TARGETS.map((t) => {
              const belowFloor = user.target_floor !== user.target_goal && t < user.target_floor;
              return (
                <button
                  key={t}
                  onClick={() => handleTargetChange(t)}
                  disabled={savingTarget || belowFloor}
                  aria-pressed={effectiveTarget === t}
                  aria-disabled={belowFloor}
                  title={belowFloor ? `Below phase minimum (${user.target_floor}%)` : undefined}
                  className={cn(
                    "nb-pressable nb-focusable flex-1 py-2.5 text-[13px] font-semibold rounded-lg",
                    effectiveTarget === t
                      ? "bg-ink text-bg"
                      : "bg-transparent border border-border text-ink-muted hover:text-ink hover:border-ink-muted",
                    (savingTarget || belowFloor) ? "opacity-50 pointer-events-none" : "",
                  )}
                >
                  {t}%
                </button>
              );
            })}
          </div>
          {targetError && (
            <p className="text-[12px] text-danger mt-2">{targetError}</p>
          )}
        </div>

        {/* Sound & haptics — opt-in, per-device, visual feedback always stays.
            Vibration fires only alongside the tick, on successful saves. */}
        <div className="nb-card-static px-5 py-4">
          <div className="flex items-center justify-between gap-3">
            <div className="min-w-0">
              <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
                Sound &amp; haptics
              </div>
              <div className="text-[13px] text-ink-muted">
                Tick and vibration on save
              </div>
            </div>
            <button
              type="button"
              role="switch"
              aria-checked={soundOn}
              aria-label="Sound and haptics"
              onClick={() => setSoundOn(!soundOn)}
              className={cn(
                // Border is constant in both states so the content box
                // never shifts; only its color changes.
                "nb-pressable nb-focusable relative h-6 w-11 flex-shrink-0 rounded-full border",
                soundOn ? "bg-ink border-transparent" : "bg-surface-elevated border-border",
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  // Explicit left/top origin: the previous version relied on
                  // the implicit static position, which centers inside a
                  // button and pushed the knob past the frame when on.
                  // Travel is 20px for symmetric 2px insets in both states.
                  "absolute left-0 top-1/2 h-5 w-5 -translate-y-1/2 rounded-full transition-transform duration-150",
                  soundOn ? "translate-x-5 bg-bg" : "translate-x-0.5 bg-ink-faint",
                )}
              />
            </button>
          </div>
        </div>

        {/* Appearance — System / Light / Dark. Client-only: switching
            touches no query cache and fires no API requests. */}
        <div className="nb-card-static px-5 py-4">
          <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-3">
            Appearance
          </div>
          <div className="flex gap-2" role="group" aria-label="Appearance">
            {(["system", "light", "dark"] as const).map((choice: ThemeChoice) => (
              <button
                key={choice}
                type="button"
                onClick={() => setTheme(choice)}
                aria-pressed={theme === choice}
                className={cn(
                  "nb-pressable nb-focusable flex-1 py-2.5 text-[13px] font-semibold rounded-lg capitalize",
                  theme === choice
                    ? "bg-ink text-bg"
                    : "bg-transparent border border-border text-ink-muted hover:text-ink hover:border-ink-muted",
                )}
              >
                {choice}
              </button>
            ))}
          </div>
        </div>

        {/* Log Out */}
        <button
          onClick={handleLogout}
          disabled={loggingOut}
          className="nb-pressable nb-focusable w-full py-3 text-[13px] font-semibold text-danger hover:bg-danger/10 rounded-lg disabled:opacity-40 disabled:pointer-events-none mt-2"
        >
          {loggingOut ? "Signing out..." : "Log Out"}
        </button>
      </div>
    </div>
  );
}
