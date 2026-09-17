import { useState, useCallback, useMemo } from "react";
import { useAuth } from "../lib/auth";
import { fetchUserProfile, patchUser, type UserProfileData } from "../lib/api";
import { cn } from "../lib/utils";
import { useCachedQuery, invalidateCache } from "../lib/useCachedQuery";

const TARGETS = [75, 80, 85] as const;

const fetcherProfile = () => fetchUserProfile();

export function Profile() {
  const { user, logout, setAttendanceTarget } = useAuth();
  const { data: apiProfile, loading, refetch } = useCachedQuery("user-profile", fetcherProfile);
  const [loggingOut, setLoggingOut] = useState(false);
  const [savingTarget, setSavingTarget] = useState(false);

  const fallbackProfile = useMemo(() => user ? {
    name: user.name,
    email: user.email,
    section: "",
    batch: "",
    attendance_target: user.attendance_target,
  } : null, [user]);

  const effectiveProfile: UserProfileData | null = apiProfile ?? fallbackProfile;

  const handleTargetChange = useCallback(
    async (target: number) => {
      if (!effectiveProfile || savingTarget || effectiveProfile.attendance_target === target) return;
      setSavingTarget(true);
      try {
        await patchUser({ attendance_target: target });
        setAttendanceTarget(target);
        // Invalidate all target-dependent caches
        invalidateCache("dashboard");
        invalidateCache("today-forecast");
        invalidateCache("semester-forecast");
        invalidateCache("upcoming-forecast");
        invalidateCache("user-profile");
        refetch();
      } catch {
        // ignore
      } finally {
        setSavingTarget(false);
      }
    },
    [effectiveProfile, savingTarget, setAttendanceTarget, refetch],
  );

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await logout();
    } catch {
      // logout always clears state
    }
  };

  if (loading && !effectiveProfile) {
    return (
      <div className="px-5 pt-8 text-center">
        <div className="text-[14px] font-medium text-ink-faint animate-pulse">
          Loading profile...
        </div>
      </div>
    );
  }

  if (!effectiveProfile) return null;

  return (
    <div className="px-5 pt-6">
      <h1 className="text-[28px] font-bold tracking-[-0.02em] leading-tight text-ink mb-6">
        Profile
      </h1>

      <div className="flex flex-col gap-3">
        {/* Name */}
        <div className="nb-card-static px-5 py-4">
          <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
            Name
          </div>
          <div className="text-[15px] font-semibold text-ink">
            {effectiveProfile.name || "Not set"}
          </div>
        </div>

        {/* Email */}
        <div className="nb-card-static px-5 py-4">
          <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
            Email
          </div>
          <div className="text-[15px] font-semibold text-ink">
            {effectiveProfile.email || "Not set"}
          </div>
        </div>

        {/* Section & Batch */}
        <div className="nb-card-static px-5 py-4">
          <div className="text-[11px] font-semibold text-ink-faint uppercase tracking-wider mb-1">
            Section & Batch
          </div>
          <div className="text-[15px] font-semibold text-ink">
            {effectiveProfile.section}
            {effectiveProfile.batch ? `-${effectiveProfile.batch}` : ""}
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
                className={cn(
                  "flex-1 py-2.5 text-[13px] font-semibold rounded-lg transition-all duration-150",
                  effectiveProfile.attendance_target === t
                    ? "bg-ink text-bg"
                    : "bg-surface-elevated text-ink-faint hover:text-ink",
                  savingTarget && "opacity-50 pointer-events-none",
                )}
              >
                {t}%
              </button>
            ))}
          </div>
        </div>

        {/* Log Out */}
        <button
          onClick={handleLogout}
          disabled={loggingOut}
          className="w-full py-3 text-[13px] font-semibold text-danger hover:bg-danger/10 rounded-lg transition-colors disabled:opacity-40 disabled:pointer-events-none mt-2"
        >
          {loggingOut ? "Signing out..." : "Log Out"}
        </button>
      </div>
    </div>
  );
}
