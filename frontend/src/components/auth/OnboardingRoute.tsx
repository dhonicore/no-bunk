import { Navigate } from "react-router-dom";
import { useAuth } from "../../lib/auth";

export function OnboardingRoute({ children }: { children: React.ReactNode }) {
  const { status, user, conflict } = useAuth();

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

  if (conflict) {
    return <Navigate to="/account-issue" replace />;
  }

  if (user?.onboarded) {
    return <Navigate to="/dashboard" replace />;
  }

  return <>{children}</>;
}
