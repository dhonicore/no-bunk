import { useEffect, useState } from "react";

export function cn(...classes: (string | undefined | null | false)[]): string {
  return classes.filter(Boolean).join(" ");
}

export function formatDate(date: Date): string {
  return date.toLocaleDateString("en-US", {
    weekday: "long",
    month: "short",
    day: "numeric",
  });
}

export function formatDay(date: Date): string {
  return date.toLocaleDateString("en-US", { weekday: "long" });
}

/** Local-timezone YYYY-MM-DD (unlike toISOString, which is UTC). */
export function isoDateString(d: Date): string {
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

/**
 * Today's local YYYY-MM-DD, kept current across midnight. Schedules a timer
 * for the next local midnight and cleans it up on unmount.
 */
export function useTodayISO(): string {
  const [todayISO, setTodayISO] = useState(() => isoDateString(new Date()));

  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;

    const scheduleMidnight = () => {
      const now = new Date();
      const nextMidnight = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 1);
      timer = setTimeout(() => {
        setTodayISO(isoDateString(new Date()));
        scheduleMidnight();
      }, nextMidnight.getTime() - now.getTime());
    };

    scheduleMidnight();
    return () => {
      if (timer !== undefined) clearTimeout(timer);
    };
  }, []);

  return todayISO;
}

/** Shift a YYYY-MM-DD string by whole days, staying in local time. */
export function addDaysISO(iso: string, delta: number): string {
  const [y, m, d] = iso.split("-").map(Number);
  const dt = new Date(y, m - 1, d);
  dt.setDate(dt.getDate() + delta);
  return isoDateString(dt);
}

/** Strict YYYY-MM-DD validation (rejects overflow like month 13). */
export function isValidISODate(s: string | null): s is string {
  if (!s || !/^\d{4}-\d{2}-\d{2}$/.test(s)) return false;
  const [y, m, d] = s.split("-").map(Number);
  if (m < 1 || m > 12 || d < 1 || d > 31) return false;
  const dt = new Date(y, m - 1, d);
  return dt.getFullYear() === y && dt.getMonth() === m - 1 && dt.getDate() === d;
}

/** "2026-09-21" → "Monday, Sep 21". Assumes a validated ISO string. */
export function prettyDay(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", {
    weekday: "long",
    month: "short",
    day: "numeric",
  });
}

export function formatTime(time: string): string {
  if (!time) return "";
  const parts = time.split(":");
  const h = parseInt(parts[0], 10);
  const m = parts[1] ?? "00";
  if (isNaN(h) || h < 0 || h > 23) return time;
  const suffix = h >= 12 ? "PM" : "AM";
  const hour12 = h === 0 ? 12 : h > 12 ? h - 12 : h;
  return m === "00" ? `${hour12} ${suffix}` : `${hour12}:${m} ${suffix}`;
}
