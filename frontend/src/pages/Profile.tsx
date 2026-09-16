import { useState, useEffect, useCallback } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { fetchUserProfile, patchUser, type UserProfileData } from "../lib/api";
import { cn } from "../lib/utils";

const TARGETS = [75, 80, 85] as const;

export function Profile() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [profile, setProfile] = useState<UserProfileData | null>(null);
  const [loading, setLoading] = useState(true);
  const [loggingOut, setLoggingOut] = useState(false);
  const [savingTarget, setSavingTarget] = useState(false);

  useEffect(() => {
    fetchUserProfile()
      .then(setProfile)
      .catch(() => {
        if (user) {
          setProfile({
            name: user.name,
            email: user.email,
            section: "",
            batch: "",
            attendance_target: 85,
          });
        }
      })
      .finally(() => setLoading(false));
  }, [user]);

  const handleTargetChange = useCallback(
    async (target: number) => {
      if (!profile || savingTarget || profile.attendance_target === target) return;
      setSavingTarget(true);
      try {
        await patchUser({ attendance_target: target });
        setProfile((prev) => (prev ? { ...prev, attendance_target: target } : prev));
      } catch {
        // ignore — profile stays on old value
      } finally {
        setSavingTarget(false);
      }
    },
    [profile, savingTarget],
  );

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await logout();
      navigate("/login", { replace: true });
    } catch {
      navigate("/login", { replace: true });
    }
  };

  if (loading) {
    return (
      <div className="px-4 pt-8 text-center">
        <div className="font-display text-[14px] font-bold text-ink-faint animate-pulse">
          Loading profile...
        </div>
      </div>
    );
  }

  return (
    <div className="px-4 pt-6">
      <h1 className="font-display text-[26px] font-bold tracking-[-0.03em] leading-tight text-ink mb-6">
        Profile
      </h1>

      <div className="flex flex-col gap-4">
        {/* Name */}
        <div className="nb-card-static px-5 py-4">
          <div className="font-display text-[11px] font-bold uppercase tracking-[0.12em] text-ink-faint mb-1">
            Name
          </div>
          <div className="font-display text-[15px] font-semibold text-ink">
            {profile?.name || "Not set"}
          </div>
        </div>

        {/* Email */}
        <div className="nb-card-static px-5 py-4">
          <div className="font-display text-[11px] font-bold uppercase tracking-[0.12em] text-ink-faint mb-1">
            Email
          </div>
          <div className="font-display text-[15px] font-semibold text-ink">
            {profile?.email || "Not set"}
          </div>
        </div>

        {/* Section & Batch */}
        <div className="nb-card-static px-5 py-4">
          <div className="font-display text-[11px] font-bold uppercase tracking-[0.12em] text-ink-faint mb-1">
            Section & Batch
          </div>
          <div className="font-display text-[15px] font-semibold text-ink">
            {profile?.section}
            {profile?.batch ? `-${profile.batch}` : ""}
          </div>
        </div>

        {/* Attendance Target */}
        <div className="nb-card-static px-5 py-4">
          <div className="font-display text-[11px] font-bold uppercase tracking-[0.12em] text-ink-faint mb-3">
            Attendance Target
          </div>
          <div className="flex gap-2">
            {TARGETS.map((t) => (
              <button
                key={t}
                onClick={() => handleTargetChange(t)}
                disabled={savingTarget}
                className={cn(
                  "flex-1 py-2.5 text-[13px] font-display font-bold border-2 transition-all",
                  profile?.attendance_target === t
                    ? "border-ink bg-ink text-surface shadow-brutal-sm"
                    : "border-border-soft bg-surface text-ink-faint hover:border-ink hover:text-ink",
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
          className="nb-btn w-full py-3 text-[13px] font-bold border-danger text-danger hover:bg-danger hover:text-white disabled:opacity-40 disabled:pointer-events-none mt-2"
        >
          {loggingOut ? "Signing out..." : "Log Out"}
        </button>
      </div>
    </div>
  );
}
