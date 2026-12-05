import { useState } from "react";
import { LogOut } from "lucide-react";
import { useAuth } from "../lib/auth";
import { cn } from "../lib/utils";
import { useSoundEnabled } from "../lib/sound";
import { useTheme, type ThemeChoice } from "../lib/theme";
import { useDocumentTitle } from "../lib/useDocumentTitle";

function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  return parts.slice(0, 2).map((p) => p[0]?.toUpperCase() ?? "").join("");
}

export function Profile() {
  useDocumentTitle("Profile");
  const { user, logout } = useAuth();
  const [loggingOut, setLoggingOut] = useState(false);
  const [soundOn, setSoundOn] = useSoundEnabled();
  const { theme, setTheme } = useTheme();

  const handleLogout = async () => {
    setLoggingOut(true);
    try {
      await logout();
    } catch {
      // logout always clears state
    }
  };

  if (!user) {
    return (
      <div className="px-4 pt-8 text-center">
        <div className="text-[14px] font-medium text-ink-faint animate-pulse">
          Loading profile…
        </div>
      </div>
    );
  }

  const cohort = [user.section, user.batch].filter(Boolean).join(" · ");

  return (
    <div className="px-4 pt-5 pb-6">
      <h1 className="font-display text-[27px] font-semibold tracking-[-0.025em] leading-tight text-ink mb-5">
        Profile
      </h1>

      <div className="nb-card-static px-4 py-4 flex items-center gap-3 mb-5">
        <span
          aria-hidden="true"
          className="grid h-11 w-11 flex-shrink-0 place-items-center rounded-full bg-accent-dim text-[14px] font-semibold text-accent"
        >
          {initials(user.name)}
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-[15px] font-semibold text-ink leading-tight truncate">
            {user.name || "Not set"}
          </p>
          <p className="text-[12px] text-ink-faint mt-0.5 truncate">
            {user.email || "No email"}
          </p>
        </div>
        {cohort && (
          <span className="text-[12px] font-medium text-ink-muted tabular-nums flex-shrink-0">
            {cohort}
          </span>
        )}
      </div>

      <h2 className="text-[11px] font-semibold text-ink-muted uppercase tracking-[0.1em] mb-2 px-0.5">
        Academic
      </h2>
      <div className="nb-card-static nb-divide overflow-hidden mb-5">
        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <span className="text-[13px] text-ink-muted">Section &amp; batch</span>
          <span className="text-[13px] font-semibold text-ink tabular-nums">
            {cohort || "Not set"}
          </span>
        </div>
        <div className="flex items-center justify-between gap-4 px-4 py-3.5">
          <span className="text-[13px] text-ink-muted">Attendance goal</span>
          <span className="text-[13px] font-semibold text-ink tabular-nums">
            {user.attendance_target}%
          </span>
        </div>
      </div>

      <h2 className="text-[11px] font-semibold text-ink-muted uppercase tracking-[0.1em] mb-2 px-0.5">
        Preferences
      </h2>
      <div className="nb-card-static nb-divide overflow-hidden mb-5">
        {/* Sound & haptics — opt-in, per-device, visual feedback always stays.
            The tick acknowledges the tap immediately; it is not a success
            signal, so a slow or failed save never delays it. */}
        <div className="flex items-center justify-between gap-4 px-4 py-3">
          <div className="min-w-0">
            <div className="text-[13px] font-medium text-ink">
              Sound &amp; haptics
            </div>
            <div className="text-[12px] text-ink-faint mt-0.5">
              Tick and vibration on tap
            </div>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={soundOn}
            aria-label="Sound and haptics"
            onClick={() => setSoundOn(!soundOn)}
            className="nb-pressable nb-focusable flex h-11 w-12 flex-shrink-0 items-center justify-center"
          >
            <span
              aria-hidden="true"
              className={cn(
                // 28px visual pill inside a 44px tap target; the border is
                // constant so the knob never shifts the content box.
                "relative block h-7 w-12 rounded-full border",
                soundOn ? "bg-accent border-accent" : "bg-surface-elevated border-border",
              )}
            >
              <span
                aria-hidden="true"
                className={cn(
                  "absolute left-0 top-1/2 h-6 w-6 -translate-y-1/2 rounded-full transition-transform duration-150",
                  soundOn ? "translate-x-5 bg-accent-ink" : "translate-x-0.5 bg-ink-faint",
                )}
              />
            </span>
          </button>
        </div>

        {/* Appearance — System / Light / Dark. Client-only: switching
            touches no query cache and fires no API requests. */}
        <div className="px-4 py-3.5">
          <div className="text-[13px] font-medium text-ink mb-2.5">
            Appearance
          </div>
          <div className="grid grid-cols-3 gap-2" role="group" aria-label="Appearance">
            {(["system", "light", "dark"] as const).map((choice: ThemeChoice) => (
              <button
                key={choice}
                type="button"
                onClick={() => setTheme(choice)}
                aria-pressed={theme === choice}
                className={cn(
                  "nb-pressable nb-focusable min-h-11 rounded-xl border px-2 text-[12px] font-semibold capitalize",
                  theme === choice
                    ? "border-accent bg-accent text-accent-ink"
                    : "border-border bg-transparent text-ink-muted hover:border-ink-faint hover:text-ink",
                )}
              >
                {choice}
              </button>
            ))}
          </div>
        </div>
      </div>

      <button
        onClick={handleLogout}
        disabled={loggingOut}
        className="nb-pressable nb-focusable flex min-h-11 w-full items-center justify-center gap-2 rounded-xl border border-danger/20 bg-danger-dim px-4 text-[13px] font-semibold text-danger hover:bg-danger/15 disabled:opacity-40 disabled:pointer-events-none"
      >
        <LogOut size={15} aria-hidden="true" />
        {loggingOut ? "Signing out…" : "Log out"}
      </button>
    </div>
  );
}
