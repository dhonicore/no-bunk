import { Suspense, lazy } from "react";
import { Routes, Route, Navigate } from "react-router-dom";
import { AuthProvider } from "./lib/auth";
import { ThemeProvider } from "./lib/theme";
import { Login } from "./pages/Login";
import { AccountIssue } from "./pages/AccountIssue";
import { ProtectedRoute } from "./components/auth/ProtectedRoute";
import { GuestRoute } from "./components/auth/GuestRoute";
import { OnboardingRoute } from "./components/auth/OnboardingRoute";
import { AppLayout } from "./components/layout/AppLayout";

// Route-split authenticated screens: Dashboard is the throttled FCP path
// (was 1356ms with everything in the initial bundle). Login stays eager.
const Dashboard = lazy(() =>
  import("./components/dashboard/Dashboard").then((m) => ({ default: m.Dashboard })),
);
const History = lazy(() =>
  import("./pages/History").then((m) => ({ default: m.History })),
);
const Timetable = lazy(() =>
  import("./pages/Timetable").then((m) => ({ default: m.Timetable })),
);
const Profile = lazy(() =>
  import("./pages/Profile").then((m) => ({ default: m.Profile })),
);
const Onboarding = lazy(() =>
  import("./pages/Onboarding").then((m) => ({ default: m.Onboarding })),
);

function RouteFallback() {
  return (
    <div
      className="min-h-dvh flex items-center justify-center"
      aria-busy="true"
      aria-label="Loading screen"
    >
      <div className="h-6 w-6 rounded-full border-2 border-ink-faint border-t-ink animate-spin" />
    </div>
  );
}

function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
        <Suspense fallback={<RouteFallback />}>
          <Routes>
          <Route path="/" element={<Navigate to="/login" replace />} />
          <Route
            path="/login"
            element={
              <GuestRoute>
                <Login />
              </GuestRoute>
            }
          />
          <Route
            path="/onboarding"
            element={
              <OnboardingRoute>
                <Onboarding />
              </OnboardingRoute>
            }
          />
          {/* Authenticated app shell — BottomNav + branding persist across tabs */}
          <Route element={<ProtectedRoute><AppLayout /></ProtectedRoute>}>
          <Route path="/dashboard" element={<Dashboard />} />
          <Route path="/timetable" element={<Timetable />} />
          <Route path="/history" element={<History />} />
          <Route path="/profile" element={<Profile />} />
          </Route>
          <Route path="/account-issue" element={<AccountIssue />} />
          <Route path="*" element={<Navigate to="/login" replace />} />
        </Routes>
        </Suspense>
      </AuthProvider>
    </ThemeProvider>
  );
}

export default App;
