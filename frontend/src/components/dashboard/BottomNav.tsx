import { NavLink } from "react-router-dom";
import { Home, CalendarDays, History, User } from "lucide-react";
import { cn } from "../../lib/utils";

const tabs = [
  { to: "/dashboard", label: "Home", Icon: Home },
  { to: "/timetable", label: "Timetable", Icon: CalendarDays },
  { to: "/history", label: "History", Icon: History },
  { to: "/profile", label: "Profile", Icon: User },
] as const;

export function BottomNav() {
  return (
    <nav className="fixed inset-x-0 bottom-0 z-50 border-t border-border bg-nav-bg pb-[env(safe-area-inset-bottom)]">
      <div className="mx-auto grid w-full max-w-lg grid-cols-4">
        {tabs.map(({ to, label, Icon }) => (
          <NavLink
            key={to}
            to={to}
            className={({ isActive }) =>
              cn(
                "nb-pressable nb-focusable relative flex min-h-14 w-full flex-col items-center justify-center gap-0.5 px-1",
                isActive ? "text-accent" : "text-ink-faint hover:text-ink-muted",
              )
            }
          >
            {({ isActive }) => (
              <>
                <span
                  aria-hidden="true"
                  className={cn(
                    "absolute top-0 h-0.5 w-6 rounded-full bg-accent transition-opacity duration-150",
                    isActive ? "opacity-100" : "opacity-0",
                  )}
                />
                <Icon size={20} strokeWidth={1.8} aria-hidden="true" />
                <span className="text-[10px] font-medium tracking-wide">{label}</span>
              </>
            )}
          </NavLink>
        ))}
      </div>
    </nav>
  );
}
