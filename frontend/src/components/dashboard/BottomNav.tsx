import { NavLink } from "react-router-dom";
import { Home, CalendarDays, History, User } from "lucide-react";
import { cn } from "../../lib/utils";

const linkClass = ({ isActive }: { isActive: boolean }) =>
  cn(
    "flex flex-col items-center gap-0.5 px-4 py-1.5 rounded-lg",
    "nb-pressable nb-focusable",
    // Active tab gets a filled pill, not just brighter text: the previous
    // ink-vs-faint distinction relied on a contrast-failing gray.
    isActive ? "text-ink bg-surface-elevated" : "text-ink-faint"
  );

export function BottomNav() {
  return (
    <nav className="fixed bottom-0 left-0 right-0 z-50 bg-nav-bg backdrop-blur-xl border-t border-border pb-[env(safe-area-inset-bottom)]">
      <div className="max-w-lg mx-auto flex items-center justify-around px-2 py-2">
        <NavLink to="/dashboard" className={linkClass}>
          <Home size={20} strokeWidth={1.8} aria-hidden="true" />
          <span className="text-[10px] font-medium tracking-wide">Home</span>
        </NavLink>
        <NavLink to="/timetable" className={linkClass}>
          <CalendarDays size={20} strokeWidth={1.8} aria-hidden="true" />
          <span className="text-[10px] font-medium tracking-wide">Timetable</span>
        </NavLink>
        <NavLink to="/history" className={linkClass}>
          <History size={20} strokeWidth={1.8} aria-hidden="true" />
          <span className="text-[10px] font-medium tracking-wide">History</span>
        </NavLink>
        <NavLink to="/profile" className={linkClass}>
          <User size={20} strokeWidth={1.8} aria-hidden="true" />
          <span className="text-[10px] font-medium tracking-wide">Profile</span>
        </NavLink>
      </div>
    </nav>
  );
}
