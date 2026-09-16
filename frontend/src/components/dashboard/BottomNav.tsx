import { NavLink } from "react-router-dom";
import { Home, CalendarDays, User } from "lucide-react";
import { cn } from "../../lib/utils";

const linkClass = ({ isActive }: { isActive: boolean }) =>
  cn(
    "flex items-center gap-2 px-3 py-1",
    isActive ? "text-ink" : "text-ink-faint"
  );

export function BottomNav() {
  return (
    <nav className="fixed bottom-0 left-0 right-0 bg-surface border-t-2 border-border z-50">
      <div className="max-w-lg mx-auto flex items-center justify-center gap-6 px-4 py-3">
        <NavLink to="/dashboard" className={linkClass}>
          <Home size={18} strokeWidth={2.5} />
          <span className="font-display text-[12px] font-bold uppercase tracking-[0.12em]">
            Home
          </span>
        </NavLink>
        <NavLink to="/timetable" className={linkClass}>
          <CalendarDays size={18} strokeWidth={2.5} />
          <span className="font-display text-[12px] font-bold uppercase tracking-[0.12em]">
            Timetable
          </span>
        </NavLink>
        <NavLink to="/profile" className={linkClass}>
          <User size={18} strokeWidth={2.5} />
          <span className="font-display text-[12px] font-bold uppercase tracking-[0.12em]">
            Profile
          </span>
        </NavLink>
      </div>
    </nav>
  );
}
