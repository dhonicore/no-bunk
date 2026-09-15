import {
  createContext,
  useContext,
  useState,
  useCallback,
  useEffect,
  useMemo,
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
  /** Set when the backend reports an account conflict (HTTP 409):
      this login's email is registered to a different user record. */
  conflict: string | null;
  login: () => Promise<void>;
  logout: () => Promise<void>;
  completeOnboarding: () => void;
  refreshProfile: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

/** Thrown by fetchProfile when the backend reports an account conflict (409). */
export class ConflictError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "ConflictError";
  }
}

/** Module-level access token for API calls. Updated on every auth change. */
let currentAccessToken: string | null = null;

export function getAccessToken(): string | null {
  return currentAccessToken;
}

const API_BASE =
  import.meta.env.VITE_API_BASE ??
  (import.meta.env.PROD ? "https://nobunk-v2.onrender.com" : "");

/**
 * Core profile fetch — accepts a pre-fetched token to avoid duplicate
 * getSession() calls.  The callers (mount effect, onAuthStateChange,
 * refreshProfile) all already have the session, so they pass the token
 * directly.
 */
async function fetchProfileWithToken(
  userId: string,
  token: string,
): Promise<User> {
  const res = await fetch(`${API_BASE}/api/users/me`, {
    headers: { Authorization: `Bearer ${token}` },
  });

  if (res.status === 404) {
    return { id: userId, name: "", email: "", onboarded: false };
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
    onboarded: profile.onboarded ?? false,
  };
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [conflict, setConflict] = useState<string | null>(null);

  // Restore session on mount — single getSession() call, token passed
  // directly to fetchProfileWithToken (no second getSession).
  useEffect(() => {
    let cancelled = false;

    (async () => {
      const {
        data: { session },
      } = await supabase.auth.getSession();

      if (cancelled) return;

      if (session?.user) {
        currentAccessToken = session.access_token;
        try {
          const profile = await fetchProfileWithToken(
            session.user.id,
            session.access_token,
          );
          if (!cancelled) {
            setConflict(null);
            setUser(profile);
            setStatus("authenticated");
          }
        } catch (err) {
          if (!cancelled) {
            setConflict(
              err instanceof ConflictError ? err.message : null,
            );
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
        setConflict(null);
        setStatus("unauthenticated");
      }
    })();

    // Listen for auth state changes (token refresh, sign out, etc.)
    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange(async (_event, session) => {
      currentAccessToken = session?.access_token ?? null;

      if (session?.user) {
        try {
          const profile = await fetchProfileWithToken(
            session.user.id,
            session.access_token,
          );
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
            onboarded: false,
          });
          setStatus("authenticated");
        }
      } else {
        setUser(null);
        setConflict(null);
        setStatus("unauthenticated");
      }
    });

    return () => {
      cancelled = true;
      subscription.unsubscribe();
    };
  }, []); // stable — no deps, runs once

  const login = useCallback(async () => {
    setConflict(null);
    await supabase.auth.signInWithOAuth({
      provider: "google",
      options: { redirectTo: window.location.origin },
    });
  }, []);

  const logout = useCallback(async () => {
    await supabase.auth.signOut();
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

  const value = useMemo<AuthContextValue>(
    () => ({
      status,
      user,
      conflict,
      login,
      logout,
      completeOnboarding,
      refreshProfile,
    }),
    [status, user, conflict, login, logout, completeOnboarding, refreshProfile],
  );

  return (
    <AuthContext.Provider value={value}>{children}</AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}
