import {
  createContext,
  useContext,
  useState,
  useCallback,
  useEffect,
  type ReactNode,
} from "react";
import { supabase } from "./supabase";

type AuthStatus = "loading" | "unauthenticated" | "authenticated";

interface User {
  id: string;
  name: string;
  email: string;
  onboarded: boolean;
}

interface AuthContextValue {
  status: AuthStatus;
  user: User | null;
  login: () => Promise<void>;
  logout: () => Promise<void>;
  completeOnboarding: () => void;
  refreshProfile: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/** Module-level access token for API calls. Updated on every auth change. */
let currentAccessToken: string | null = null;

export function getAccessToken(): string | null {
  return currentAccessToken;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");

  const fetchProfile = useCallback(async (userId: string): Promise<User> => {
    const { data: sessionData } = await supabase.auth.getSession();
    const token = sessionData.session?.access_token;
    if (!token) throw new Error("No session");

    const API_BASE = import.meta.env.VITE_API_BASE ?? "";
    const res = await fetch(`${API_BASE}/api/users/me`, {
      headers: { Authorization: `Bearer ${token}` },
    });

    if (res.status === 404) {
      return {
        id: userId,
        name: "",
        email: sessionData.session?.user?.email ?? "",
        onboarded: false,
      };
    }

    if (!res.ok) throw new Error(`Failed to fetch profile: ${res.status}`);

    const profile = await res.json();
    return {
      id: userId,
      name: profile.name ?? "",
      email: profile.email ?? sessionData.session?.user?.email ?? "",
      onboarded: profile.onboarded ?? false,
    };
  }, []);

  // Restore session on mount
  useEffect(() => {
    let cancelled = false;

    (async () => {
      const { data: { session } } = await supabase.auth.getSession();

      if (cancelled) return;

      if (session?.user) {
        currentAccessToken = session.access_token;
        try {
          const profile = await fetchProfile(session.user.id);
          if (!cancelled) {
            setUser(profile);
            setStatus("authenticated");
          }
        } catch {
          if (!cancelled) {
            setUser({
              id: session.user.id,
              name: "",
              email: session.user.email ?? "",
              onboarded: false,
            });
            setStatus("authenticated");
          }
        }
      } else {
        currentAccessToken = null;
        setStatus("unauthenticated");
      }
    })();

    // Listen for auth state changes (token refresh, sign out, etc.)
    const { data: { subscription } } = supabase.auth.onAuthStateChange(
      async (_event, session) => {
        currentAccessToken = session?.access_token ?? null;

        if (session?.user) {
          try {
            const profile = await fetchProfile(session.user.id);
            setUser(profile);
            setStatus("authenticated");
          } catch {
            setUser({
              id: session.user.id,
              name: "",
              email: session.user.email ?? "",
              onboarded: false,
            });
            setStatus("authenticated");
          }
        } else {
          setUser(null);
          setStatus("unauthenticated");
        }
      }
    );

    return () => {
      cancelled = true;
      subscription.unsubscribe();
    };
  }, [fetchProfile]);

  const login = useCallback(async () => {
    await supabase.auth.signInWithOAuth({
      provider: "google",
      options: {
        redirectTo: window.location.origin,
      },
    });
  }, []);

  const logout = useCallback(async () => {
    await supabase.auth.signOut();
    currentAccessToken = null;
    setUser(null);
    setStatus("unauthenticated");
  }, []);

  const completeOnboarding = useCallback(() => {
    setUser((prev) => {
      if (!prev) return prev;
      return { ...prev, onboarded: true };
    });
  }, []);

  const refreshProfile = useCallback(async () => {
    const { data: { session } } = await supabase.auth.getSession();
    if (session?.user) {
      currentAccessToken = session.access_token;
      const profile = await fetchProfile(session.user.id);
      setUser(profile);
    }
  }, [fetchProfile]);

  return (
    <AuthContext.Provider
      value={{ status, user, login, logout, completeOnboarding, refreshProfile }}
    >
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
