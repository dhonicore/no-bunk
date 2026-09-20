import { useState, useCallback } from "react";
import { useAuth } from "../lib/auth";
import { patchUser } from "../lib/api";
import { cn } from "../lib/utils";
import { invalidateCache } from "../lib/useCachedQuery";

const TARGETS = [75, 80, 85] as const;

export function Profile() {
  const { user, logout, setAttendanceTarget } = useAuth();
  const [loggingOut, setLoggingOut] = useState(false);
  const [savingTarget, setSavingTarget] = useState(false);
  const [pendingTarget, setPendingTarget] = useState<number | null>(null);
  const [targetError, setTargetError] = useState<string | null>(null);

  const handleTargetChange = useCallback(
    async (target: number) => {
      // Optimistic highlight: the button responds immediately, matching
      // the Dashboard behavior, and reverts if the save fails.
      const current = pendingTarget ?? user?.attendance_target;
      if (!user || savingTarget || target === current) return;
      setPendingTarget(target);
      setSavingTarget(true);
      setTargetError(null);
      try {
        await patchUser({ attendance_target: target });
        setAttendanceTarget(target);
        invalidateCache("dashboard");
        invalidateCache("today-forecast");
        invalidateCache("semester-forecast");
        invalidateCache("upcoming-forecast");
      } catch {
        setTargetError("Failed to save target. Please try again.");
      } finally {
        setPendingTarget(null);
        setSavingTarget(false);
      }
    },
    [user, savingTarget, pendingTarget, setAttendanceTarget],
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

  const effectiveTarget = pendingTarget ?? user.attendance_target;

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
          <div className="text-[15px] font-semibold text-ink">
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
          <div className="flex gap-2">
            {TARGETS.map((t) => (
              <button
                key={t}
                onClick={() => handleTargetChange(t)}
                disabled={savingTarget}
                aria-pressed={effectiveTarget === t}
                className={cn(
                  "nb-pressable nb-focusable flex-1 py-2.5 text-[13px] font-semibold rounded-lg",
                  effectiveTarget === t
                    ? "bg-ink text-bg"
                    : "bg-surface-elevated text-ink-faint border border-border hover:text-ink hover:border-ink-muted",
                  savingTarget && "opacity-50 pointer-events-none",
                )}
              >
                {t}%
              </button>
            ))}
          </div>
          {targetError && (
            <p className="text-[12px] text-danger mt-2">{targetError}</p>
          )}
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
