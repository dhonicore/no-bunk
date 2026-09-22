import { Routes, Route, Navigate } from "react-router-dom";
import { AuthProvider } from "./lib/auth";
import { ThemeProvider } from "./lib/theme";
import { Login } from "./pages/Login";
import { Onboarding } from "./pages/Onboarding";
import { AccountIssue } from "./pages/AccountIssue";
import { Timetable } from "./pages/Timetable";
import { History } from "./pages/History";
import { Profile } from "./pages/Profile";
import { Dashboard } from "./components/dashboard/Dashboard";
import { ProtectedRoute } from "./components/auth/ProtectedRoute";
import { GuestRoute } from "./components/auth/GuestRoute";
import { OnboardingRoute } from "./components/auth/OnboardingRoute";
import { AppLayout } from "./components/layout/AppLayout";

function App() {
  return (
    <ThemeProvider>
      <AuthProvider>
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
      </AuthProvider>
    </ThemeProvider>
  );
}

export default App;
