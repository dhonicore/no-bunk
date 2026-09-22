import { Navigate } from "react-router-dom";
import { useAuth } from "../lib/auth";

export function AccountIssue() {
  const { status, user, conflict, logout } = useAuth();

  if (status === "loading") {
    return (
      <div className="min-h-dvh bg-bg flex items-center justify-center">
        <div className="text-[14px] font-medium text-ink-faint animate-pulse">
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

  return (
    <div className="min-h-dvh bg-bg flex flex-col items-center justify-center px-5">
      <div className="max-w-lg w-full px-5 sm:px-8 py-8">
        <h1 className="text-[24px] sm:text-[28px] font-bold tracking-[-0.02em] text-ink mb-3">
          Account issue
        </h1>
        <div className="px-4 py-2.5 bg-danger/10 rounded-lg mb-6">
          <p className="text-[13px] font-semibold text-danger">{conflict}</p>
        </div>
        <p className="text-[14px] text-ink-muted mb-8">
          Your attendance data is safe. Please contact support to merge your
          accounts, then try again — or sign out and use your original login.
        </p>
        <div className="flex gap-3">
          <button
            onClick={() => window.location.reload()}
            className="nb-btn nb-focusable nb-btn-primary flex-1 py-3 text-[13px] font-bold"
          >
            Try again
          </button>
          <button onClick={logout} className="nb-btn nb-focusable flex-1 py-3 text-[13px]">
            Sign out
          </button>
        </div>
      </div>
    </div>
  );
}
