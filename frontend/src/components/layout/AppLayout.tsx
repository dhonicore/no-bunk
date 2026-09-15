import { Outlet } from "react-router-dom";
import { BottomNav } from "../dashboard/BottomNav";

/**
 * Persistent application shell for authenticated routes.
 *
 * The branding header and BottomNav are rendered here once and persist
 * across route changes (Dashboard ↔ Timetable).  Child routes render
 * into <Outlet /> without causing the shell to remount.
 *
 * BottomNav is now authoritative from this layout — individual page
 * components must NOT render their own BottomNav.
 */
export function AppLayout() {
  return (
    <div className="min-h-dvh bg-bg pb-16">
      {/* Branding */}
      <div className="px-4 py-3 flex items-center justify-between border-b-2 border-border bg-surface">
        <span className="font-display text-[13px] font-bold uppercase tracking-[0.18em]">
          NoBunk
        </span>
      </div>

      {/* Page content — Dashboard or Timetable */}
      <Outlet />

      {/* Persistent bottom navigation */}
      <BottomNav />
    </div>
  );
}
