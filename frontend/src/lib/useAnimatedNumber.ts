import { useEffect, useRef, useState } from "react";

function prefersReducedMotion(): boolean {
  if (typeof window === "undefined" || typeof window.matchMedia !== "function") {
    return false;
  }
  return window.matchMedia("(prefers-reduced-motion: reduce)").matches;
}

/**
 * Display-only number transition. The initial value is rendered exactly so
 * tests and first paint never see a made-up intermediate number; later
 * changes ease from the previous value over ~220ms. Attendance values
 * themselves always come from the backend.
 */
export function useAnimatedNumber(value: number, duration = 220): number {
  const [display, setDisplay] = useState(value);
  const previousRef = useRef(value);

  useEffect(() => {
    const from = previousRef.current;
    const to = value;
    previousRef.current = value;

    if (from === to || prefersReducedMotion() || typeof window === "undefined") {
      setDisplay(to);
      return;
    }

    let frame = 0;
    // Use the first animation frame's timestamp as the origin instead of
    // performance.now(): browsers and test environments can use different
    // time origins, and a negative elapsed time would overshoot the value.
    let start: number | null = null;
    const tick = (now: number) => {
      if (start === null) start = now;
      const progress = Math.min(1, Math.max(0, (now - start) / duration));
      const eased = 1 - Math.pow(1 - progress, 3);
      setDisplay(from + (to - from) * eased);
      if (progress < 1) frame = requestAnimationFrame(tick);
    };
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [value, duration]);

  return display;
}

/** 84.6 → "84.6", 90 → "90". Backend values are already rounded to 1dp. */
export function formatPct(value: number): string {
  return Number(value.toFixed(1)).toString();
}
