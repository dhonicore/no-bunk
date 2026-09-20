import { Outlet, useLocation } from "react-router-dom";
import { BottomNav } from "../dashboard/BottomNav";

export function AppLayout() {
  const { pathname } = useLocation();
  return (
    <div className="min-h-dvh bg-bg pb-[calc(56px+env(safe-area-inset-bottom))]">
      {/* Subtle entrance per navigation — runs after the route swaps,
          never delays navigation itself. */}
      <div key={pathname} className="nb-page-enter">
        <Outlet />
      </div>
      <BottomNav />
    </div>
  );
}
