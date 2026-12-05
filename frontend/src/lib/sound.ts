import { useState } from "react";

/**
 * Optional tap feedback for attendance actions.
 *
 * - Opt-in only: defaults to OFF, toggled from Profile.
 * - Per-device preference (localStorage), never synced to the backend.
 * - Sound acknowledges the tap, not database persistence. It plays in the
 *   same interaction cycle as the optimistic visual change, so a slow
 *   network never delays it. Failure is communicated by the rollback and
 *   error copy, never by withholding the tap tick.
 * - No audio assets, no library: a short synthesized tick per tap.
 */

const STORAGE_KEY = "nobunk:sound";

export function useSoundEnabled(): [boolean, (enabled: boolean) => void] {
  const [enabled, setEnabled] = useState<boolean>(() => {
    try {
      return localStorage.getItem(STORAGE_KEY) === "on";
    } catch {
      return false;
    }
  });

  const set = (next: boolean) => {
    setEnabled(next);
    try {
      localStorage.setItem(STORAGE_KEY, next ? "on" : "off");
    } catch {
      /* private mode etc. — sound just won't persist */
    }
  };

  return [enabled, set];
}

let sharedCtx: AudioContext | null = null;
let sharedCtor: typeof AudioContext | null = null;

function getCtx(): AudioContext | null {
  try {
    if (typeof window === "undefined") return null;
    const Ctor =
      window.AudioContext ??
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!Ctor) return null;
    // Tests/HMR can swap the constructor. Recreate rather than silently
    // reusing a context created by a different implementation.
    if (sharedCtx && sharedCtor !== Ctor) {
      try {
        void sharedCtx.close();
      } catch {
        /* ignore */
      }
      sharedCtx = null;
    }
    sharedCtx ??= new Ctor();
    sharedCtor = Ctor;
    return sharedCtx;
  } catch {
    return null;
  }
}

/**
 * Warms the AudioContext synchronously inside the user gesture (call this
 * before any await). A context created after the network round-trip starts
 * suspended on slow connections, which would leave the tick silent.
 */
export function primeAudio(): void {
  const ctx = getCtx();
  if (ctx && ctx.state === "suspended") {
    try {
      void ctx.resume();
    } catch {
      /* ignore — playConfirm degrades to silence */
    }
  }
}

export type TapTone = "present" | "absent" | "neutral";

const TONE_FREQUENCY: Record<TapTone, number> = {
  present: 720,
  absent: 430,
  neutral: 660,
};

const TONE_DURATION: Record<TapTone, number> = {
  present: 0.07,
  absent: 0.09,
  neutral: 0.07,
};

const TONE_GAIN: Record<TapTone, number> = {
  present: 0.1,
  absent: 0.09,
  neutral: 0.09,
};

const VIBRATION_PATTERN: Record<TapTone, number[]> = {
  present: [10],
  absent: [18],
  neutral: [12],
};

/**
 * Restrained haptic tick on tap. Progressive enhancement: no-ops where
 * unsupported (notably iOS Safari), skipped under prefers-reduced-motion,
 * and always paired with the visual press/optimistic state.
 */
export function vibrateTap(tone: TapTone = "neutral"): void {
  try {
    if (typeof window === "undefined" || typeof navigator === "undefined") return;
    if (
      typeof window.matchMedia === "function" &&
      window.matchMedia("(prefers-reduced-motion: reduce)").matches
    ) {
      return;
    }
    const vibrate =
      (navigator as Navigator & { vibrate?: (pattern: number[]) => boolean })
        .vibrate;
    if (typeof vibrate !== "function") return;
    vibrate.call(navigator, VIBRATION_PATTERN[tone]);
  } catch {
    /* Haptics must never break the UI. */
  }
}

/**
 * Short tactile tick. Never throws. Call synchronously from the tap handler
 * so it shares the user-activation window with the optimistic UI update.
 * Present is slightly brighter, absent slightly lower and longer; both are
 * deliberately restrained.
 */
export function playTap(tone: TapTone = "neutral"): void {
  try {
    const ctx = getCtx();
    if (!ctx) return;
    if (ctx.state === "suspended") {
      void ctx.resume();
    }

    const t = ctx.currentTime;
    const duration = TONE_DURATION[tone];
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(TONE_FREQUENCY[tone], t);
    gain.gain.setValueAtTime(0.0001, t);
    gain.gain.exponentialRampToValueAtTime(TONE_GAIN[tone], t + 0.012);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + duration);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(t);
    osc.stop(t + duration + 0.01);
  } catch {
    /* Audio must never break the UI. */
  }
}

/** Backwards-compatible aliases for non-attendance callers/tests. */
export function vibrateTick(): void {
  vibrateTap("neutral");
}

export function playConfirm(): void {
  playTap("neutral");
}
