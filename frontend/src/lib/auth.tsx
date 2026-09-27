import {
  createContext,
  useContext,
  useState,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  type ReactNode,
} from "react";
import { supabase } from "./supabase";

type AuthStatus = "loading" | "unauthenticated" | "authenticated";

interface User {
  id: string;
  name: string;
  email: string;
  section: string;
  batch: string;
  onboarded: boolean;
  attendance_target: number;
  target_floor: number;
  target_goal: number;
}

interface AuthStateContextValue {
  status: AuthStatus;
  user: User | null;
  conflict: string | null;
}

interface AuthActionsContextValue {
  login: () => Promise<void>;
  logout: () => Promise<void>;
  completeOnboarding: () => void;
  refreshProfile: () => Promise<void>;
  setAttendanceTarget: (target: number) => void;
}

const AuthStateContext = createContext<AuthStateContextValue | null>(null);
const AuthActionsContext = createContext<AuthActionsContextValue | null>(null);

export class ConflictError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ConflictError";
  }
}

let currentAccessToken: string | null = null;

export function getAccessToken(): string | null {
  return currentAccessToken;
}

const API_BASE =
  import.meta.env.VITE_API_BASE ??
  (import.meta.env.PROD ? "https://nobunk-v2.onrender.com" : "");

async function fetchProfileWithToken(
  userId: string,
  token: string,
): Promise<User> {
  const res = await fetch(`${API_BASE}/api/users/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });

  if (res.status === 404) {
    return { id: userId, name: "", email: "", section: "", batch: "", onboarded: false, attendance_target: 85, target_floor: 85, target_goal: 85 };
  }

  if (res.status === 409) {
    let detail =
      "This login's email address is already registered to a different account.";
    try {
      const body = await res.json();
      if (body?.detail) detail = String(body.detail);
    } catch {
      /* keep default */
    }
    throw new ConflictError(detail);
  }

  if (!res.ok) throw new Error(`Failed to fetch profile: ${res.status}`);

  const profile = await res.json();
  return {
    id: userId,
    name: profile.name ?? "",
    email: profile.email ?? "",
    section: profile.section ?? "",
    batch: profile.batch ?? "",
    onboarded: profile.onboarded ?? false,
    attendance_target: Number(profile.attendance_target ?? 85),
    target_floor: Number(profile.target_floor ?? profile.attendance_target ?? 85),
    target_goal: Number(profile.target_goal ?? profile.attendance_target ?? 85),
  };
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [conflict, setConflict] = useState<string | null>(null);
  const signingOut = useRef(false);
  const profileFetched = useRef(false);

  useEffect(() => {
    let initialised = false;

    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange(async (event, session) => {
      if (signingOut.current) return;

      // During init: only accept INITIAL_SESSION.
      if (!initialised && event !== "INITIAL_SESSION") return;
      if (event === "INITIAL_SESSION") initialised = true;

      // After the first successful profile fetch, skip any trailing
      // SIGNED_IN from the init recovery (Supabase JS fires both
      // INITIAL_SESSION and SIGNED_IN during bootstrap — we only need
      // one /api/users/me call).  Reset on logout so explicit
      // re-authentication still works.
      if (event === "SIGNED_IN" && profileFetched.current) return;

      currentAccessToken = session?.access_token ?? null;

      if (session?.user) {
        try {
          const profile = await fetchProfileWithToken(
            session.user.id,
            session.access_token,
          );
          profileFetched.current = true;
          setConflict(null);
          setUser(profile);
          setStatus("authenticated");
        } catch (err) {
          setConflict(
            err instanceof ConflictError ? err.message : null,
          );
          setUser({
            id: session.user.id,
            name: "",
            email: session.user.email ?? "",
            section: "",
            batch: "",
            onboarded: false,
            attendance_target: 85,
            target_floor: 85,
            target_goal: 85,
          });
          setStatus("authenticated");
        }
      } else {
        setUser(null);
        setConflict(null);
        setStatus("unauthenticated");
      }
    });

    return () => subscription.unsubscribe();
  }, []);

  const login = useCallback(async () => {
    setConflict(null);
    await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: window.location.origin },
    });
  }, []);

  const logout = useCallback(async () => {
    signingOut.current = true;
    profileFetched.current = false;
    await supabase.auth.signOut({ scope: "global" });
    currentAccessToken = null;
    setUser(null);
    setConflict(null);
    setStatus("unauthenticated");
  }, []);

  const completeOnboarding = useCallback(() => {
    setUser((prev) => (prev ? { ...prev, onboarded: true } : prev));
  }, []);

  const refreshProfile = useCallback(async () => {
    const {
      data: { session },
    } = await supabase.auth.getSession();
    if (session?.user) {
      currentAccessToken = session.access_token;
      const profile = await fetchProfileWithToken(
        session.user.id,
        session.access_token,
      );
      setUser(profile);
    }
  }, []);

  const setAttendanceTarget = useCallback((target: number) => {
    setUser((prev) => (prev ? { ...prev, attendance_target: target, target_goal: target } : prev));
  }, []);

  const stateValue = useMemo<AuthStateContextValue>(
    () => ({ status, user, conflict }),
    [status, user, conflict],
  );

  const actionsValue = useMemo<AuthActionsContextValue>(
    () => ({ login, logout, completeOnboarding, refreshProfile, setAttendanceTarget }),
    [login, logout, completeOnboarding, refreshProfile, setAttendanceTarget],
  );

  return (
    <AuthStateContext.Provider value={stateValue}>
      <AuthActionsContext.Provider value={actionsValue}>
        {children}
      </AuthActionsContext.Provider>
    </AuthStateContext.Provider>
  );
}

export function useAuthState(): AuthStateContextValue {
  const ctx = useContext(AuthStateContext);
  if (!ctx) throw new Error("useAuthState must be used within AuthProvider");
  return ctx;
}

export function useAuthActions(): AuthActionsContextValue {
  const ctx = useContext(AuthActionsContext);
  if (!ctx) throw new Error("useAuthActions must be used within AuthProvider");
  return ctx;
}

// Backward compatibility
export function useAuth(): AuthStateContextValue & AuthActionsContextValue {
  const state = useAuthState();
  const actions = useAuthActions();
  return { ...state, ...actions };
}
