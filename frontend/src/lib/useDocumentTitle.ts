import { useEffect } from "react";

/**
 * Sets document.title while a screen is mounted, restoring the default
 * on unmount. Tab titles help identify screens in tab switchers and
 * installed-PWA windows. No-op during server rendering.
 */
export function useDocumentTitle(title: string): void {
  useEffect(() => {
    if (typeof document === "undefined") return;
    const previous = document.title;
    document.title = title ? `${title} · NoBunk` : "NoBunk";
    return () => {
      document.title = previous;
    };
  }, [title]);
}
