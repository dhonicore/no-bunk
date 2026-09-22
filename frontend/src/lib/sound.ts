import { useState } from "react";

/**
 * Optional confirmation sound for attendance actions.
 *
 * - Opt-in only: defaults to OFF, toggled from Profile.
 * - Per-device preference (localStorage), never synced to the backend.
 * - Sound is never the only confirmation: every action also has a
 *   visual state change (highlight, checkmark, error text).
 * - No audio assets, no library: a single soft tick synthesized with
 *   WebAudio on each successful save (one sound per user action).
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

function getCtx(): AudioContext | null {
  try {
    if (typeof window === "undefined") return null;
    const Ctor =
      window.AudioContext ??
      (window as unknown as { webkitAudioContext?: typeof AudioContext })
        .webkitAudioContext;
    if (!Ctor) return null;
    sharedCtx ??= new Ctor();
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

/**
 * Restrained haptic tick on successful saves. Progressive enhancement:
 * no-ops where unsupported (notably iOS Safari), skipped under
 * prefers-reduced-motion, and always paired with visual confirmation.
 * Call only alongside playConfirm so the two never diverge.
 */
export function vibrateTick(): void {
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
    vibrate.call(navigator, [12]);
  } catch {
    /* Haptics must never break the UI. */
  }
}

/** Soft 90ms tactile tick. Never throws; never plays without a saved action. */
export function playConfirm(): void {
  try {
    const ctx = getCtx();
    if (!ctx) return;
    if (ctx.state === "suspended") {
      void ctx.resume();
    }

    const t = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.setValueAtTime(660, t);
    gain.gain.setValueAtTime(0.0001, t);
    gain.gain.exponentialRampToValueAtTime(0.12, t + 0.015);
    gain.gain.exponentialRampToValueAtTime(0.0001, t + 0.09);
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start(t);
    osc.stop(t + 0.1);
  } catch {
    /* Audio must never break the UI. */
  }
}
