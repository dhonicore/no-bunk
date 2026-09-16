import { useState, useEffect } from "react";
import { useNavigate } from "react-router-dom";
import { useAuth } from "../lib/auth";
import { fetchUserProfile, type UserProfileData } from "../lib/api";

export function Profile() {
  const { user, logout } = useAuth();
  const navigate = useNavigate();
  const [profile, setProfile] = useState<UserProfileData | null>(null);
  const [loading, setLoading] = useState(true);
  const [loggingOut, setLoggingOut] = useState(false);

  useEffect(() => {
    fetchUserProfile()
      .then(setProfile)
      .catch(() => {
        // Fallback to auth context data
        if (user) {
          setProfile({ name: user.name, email: user.email, section: "", batch: "" });
        }
      })
      .finally(() => setLoading(false));
  }, [user]);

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
