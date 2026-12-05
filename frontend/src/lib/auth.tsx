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
import { clearAllCachedQueries, setCacheIdentity } from "./useCachedQuery";

type AuthStatus = "loading" | "unauthenticated" | "authenticated";

interface User {
  id: string;
  name: string;
  email: string;
  section: string;
  batch: string;
  onboarded: boolean;
  attendance_target: number;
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
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), 12000);
  let res: Response;
  try {
    res = await fetch(`${API_BASE}/api/users/me`, {
      headers: { Authorization: `Bearer ${token}` },
      signal: controller.signal,
    });
  } finally {
    clearTimeout(timer);
  }

  if (res.status === 404) {
    return { id: userId, name: "", email: "", section: "", batch: "", onboarded: false, attendance_target: 85 };
  }

  if (res.status === 409) {
    // Never render a backend-supplied detail string: keep the client-side
    // message fixed so server internals cannot be surfaced through the UI.
    throw new ConflictError(
      "This login's email address is already registered to a different account.",
    );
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
  };
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [status, setStatus] = useState<AuthStatus>("loading");
  const [conflict, setConflict] = useState<string | null>(null);
  const signingOut = useRef(false);
  const profileFetched = useRef(false);
  const profileFetchInFlight = useRef(false);
  const lastProfileUserId = useRef<string | null>(null);
  // Guards against a slower, older profile request overwriting a newer one
  // (e.g. rapid cross-tab identity changes).
  const profileReqId = useRef(0);

  useEffect(() => {
    let initialised = false;

    const {
      data: { subscription },
    } = supabase.auth.onAuthStateChange(async (event, session) => {
      if (signingOut.current) return;

      // During init: only accept INITIAL_SESSION.
      if (!initialised && event !== "INITIAL_SESSION") return;
      if (event === "INITIAL_SESSION") initialised = true;

      const sessionUserId = session?.user?.id ?? null;
      // Scope the API cache to the verified session identity on every auth
      // event. setCacheIdentity clears the cache itself when the identity
      // changes, so this also covers transitions that bypass onAuthStateChange.
      setCacheIdentity(sessionUserId);
      const previousUserId = lastProfileUserId.current;
      // A different identity invalidates any de-duplication from the
      // previous user (e.g. a cross-tab sign-in). On the very first event
      // there is no previous identity, so leave in-flight initial requests
      // alone.
      if (sessionUserId && sessionUserId !== previousUserId) {
        profileFetched.current = false;
        profileFetchInFlight.current = false;
        profileReqId.current += 1; // invalidate any in-flight older profile
        lastProfileUserId.current = sessionUserId;
        if (previousUserId) {
          clearAllCachedQueries(); // never show the previous user's cached data
        }
      }

      // Always update the token first — including on a late SIGNED_IN.
      currentAccessToken = session?.access_token ?? null;

      if (session?.user) {
        // Supabase fires a trailing SIGNED_IN during bootstrap. Skip the
        // duplicate request while the first one is running or already
        // succeeded — but a FAILED bootstrap leaves the flag false so the
        // trailing event can retry instead of trapping the user in a
        // placeholder profile.
        if (event === "SIGNED_IN" && (profileFetched.current || profileFetchInFlight.current)) {
          return;
        }
        profileFetchInFlight.current = true;
        const reqId = ++profileReqId.current;
        try {
          const profile = await fetchProfileWithToken(
            session.user.id,
            session.access_token,
          );
          if (reqId !== profileReqId.current) return;
          profileFetched.current = true;
          setConflict(null);
          setUser(profile);
          setStatus("authenticated");
        } catch (err) {
          if (reqId !== profileReqId.current) return;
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
          });
          setStatus("authenticated");
        } finally {
          if (reqId === profileReqId.current) profileFetchInFlight.current = false;
        }
      } else {
        profileFetched.current = false;
        profileFetchInFlight.current = false;
        profileReqId.current += 1;
        lastProfileUserId.current = null;
        clearAllCachedQueries();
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
    profileFetchInFlight.current = false;
    profileReqId.current += 1;
    lastProfileUserId.current = null;
    clearAllCachedQueries();
    setCacheIdentity(null);
    try {
      await supabase.auth.signOut({ scope: "global" });
    } finally {
      // Never leave the auth callback permanently disabled after a logout.
      signingOut.current = false;
    }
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
      // A session refresh must not silently adopt a different identity.
      if (lastProfileUserId.current && lastProfileUserId.current !== session.user.id) {
        clearAllCachedQueries();
      }
      lastProfileUserId.current = session.user.id;
      setCacheIdentity(session.user.id);
      currentAccessToken = session.access_token;
      const reqId = ++profileReqId.current;
      const profile = await fetchProfileWithToken(
        session.user.id,
        session.access_token,
      );
      if (reqId === profileReqId.current) setUser(profile);
    }
  }, []);

  const setAttendanceTarget = useCallback((target: number) => {
    setUser((prev) => (prev ? { ...prev, attendance_target: target } : prev));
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
