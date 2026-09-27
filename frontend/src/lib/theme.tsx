import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

/**
 * Appearance system: System / Light / Dark.
 *
 * - Stored per-device in localStorage (`nobunk:theme`), default Dark so
 *   existing users see zero visual change until they opt in.
 * - Applied via `data-theme` on <html>; all Tailwind color utilities
 *   resolve through `@theme inline` vars, so switching touches no query
 *   cache, fires no API requests, and resets no application state.
 * - System mode follows the OS preference live.
 * - The inline script in index.html applies the stored choice before
 *   first paint to avoid a flash of the wrong theme.
 */

export type ThemeChoice = "system" | "light" | "dark";
export type ResolvedTheme = "light" | "dark";

const STORAGE_KEY = "nobunk:theme";
const META_SELECTOR = 'meta[name="theme-color"]';
const THEME_COLORS: Record<ResolvedTheme, string> = {
  light: "#F4F2ED",
  dark: "#0E0E10",
};

function systemTheme(): ResolvedTheme {
  try {
    return window.matchMedia("(prefers-color-scheme: light)").matches
      ? "light"
      : "dark";
  } catch {
    return "dark";
  }
}

export function resolveTheme(choice: ThemeChoice): ResolvedTheme {
  if (choice === "light" || choice === "dark") return choice;
  return systemTheme();
}

export function readStoredTheme(): ThemeChoice {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    return v === "light" || v === "dark" || v === "system" ? v : "dark";
  } catch {
    return "dark";
  }
}

/** Apply a choice to the document. Never throws; never fetches. */
export function applyTheme(choice: ThemeChoice): void {
  try {
    const resolved = resolveTheme(choice);
    const root = document.documentElement;
    root.dataset.theme = resolved;
    const meta = document.querySelector(META_SELECTOR);
    if (meta) meta.setAttribute("content", THEME_COLORS[resolved]);
    // Brief color cross-fade. Skipped under reduced motion by CSS.
    root.classList.add("theming");
    window.setTimeout(() => root.classList.remove("theming"), 260);
  } catch {
    /* Appearance must never break the app. */
  }
}

interface ThemeContextValue {
  theme: ThemeChoice;
  setTheme: (choice: ThemeChoice) => void;
}

const ThemeContext = createContext<ThemeContextValue>({
  theme: "dark",
  setTheme: () => {},
});

export function ThemeProvider({ children }: { children: ReactNode }) {
  const [theme, setThemeState] = useState<ThemeChoice>(readStoredTheme);

  useEffect(() => {
    applyTheme(theme);
  }, [theme]);

  // Follow OS changes, but only while System is selected.
  useEffect(() => {
    if (theme !== "system") return;
    let mq: MediaQueryList | null = null;
    try {
      mq = window.matchMedia("(prefers-color-scheme: light)");
    } catch {
      return;
    }
    if (!mq || typeof mq.addEventListener !== "function") return;
    const onChange = () => applyTheme("system");
    mq.addEventListener("change", onChange);
    return () => mq.removeEventListener("change", onChange);
  }, [theme]);

  const setTheme = (choice: ThemeChoice) => {
    setThemeState(choice);
    try {
      localStorage.setItem(STORAGE_KEY, choice);
    } catch {
      /* private mode etc. — preference just won't persist */
    }
  };

  const value = useMemo(() => ({ theme, setTheme }), [theme]);

  return (
    <ThemeContext.Provider value={value}>
      {children}
    </ThemeContext.Provider>
  );
}

export function useTheme(): ThemeContextValue {
  return useContext(ThemeContext);
}
