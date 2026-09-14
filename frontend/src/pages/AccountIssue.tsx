import { Navigate, useNavigate } from "react-router-dom";
import { useAuth } from "../lib/auth";

/**
 * Shown when the backend reports an account conflict (HTTP 409):
 * this login's email is already registered to a different user record.
 * Rendered INSTEAD of onboarding — onboarding cannot proceed until the
 * accounts are merged, so dumping the user there is a dead end.
 */
export function AccountIssue() {
  const { status, user, conflict, logout, refreshProfile } = useAuth();
  const navigate = useNavigate();

  if (status === "loading") {
    return (
      <div className="min-h-dvh bg-bg flex items-center justify-center">
        <div className="font-display text-[14px] font-bold text-ink-faint animate-pulse">
          Loading...
        </div>
      </div>
    );
  }

  if (status === "unauthenticated") {
    return <Navigate to="/login" replace />;
  }

  if (!conflict) {
    return <Navigate to={user?.onboarded ? "/dashboard" : "/onboarding"} replace />;
  }

  const retry = async () => {
    try {
      await refreshProfile();
      navigate("/dashboard", { replace: true });
    } catch {
      /* conflict state stays set; screen remains */
    }
  };

  return (
    <div className="min-h-dvh bg-bg flex flex-col items-center justify-center px-5">
      <div className="nb-card-static max-w-lg w-full px-5 sm:px-8 py-8">
        <p className="font-display text-[11px] font-bold uppercase tracking-[0.18em] text-ink-muted mb-2">
          Account issue
        </p>
        <h1 className="font-display text-[24px] sm:text-[28px] font-bold tracking-[-0.02em] text-ink mb-3">
          Your login needs attention
        </h1>
        <div className="px-4 py-2.5 border-2 border-danger bg-danger-bg mb-6">
          <p className="font-display text-[13px] font-bold text-danger">{conflict}</p>
        </div>
        <p className="font-body text-[14px] text-ink-muted mb-8">
          Your attendance data is safe. Please contact support to merge your
          accounts, then try again — or sign out and use your original login.
        </p>
        <div className="flex gap-3">
          <button onClick={retry} className="nb-btn nb-btn-primary flex-1 py-3 text-[13px] font-bold">
            Try again
          </button>
          <button onClick={logout} className="nb-btn flex-1 py-3 text-[13px]">
            Sign out
          </button>
        </div>
      </div>
    </div>
  );
}
