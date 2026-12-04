import { Outlet, useLocation } from "react-router-dom";
import { BottomNav } from "../dashboard/BottomNav";
import { useOnlineStatus } from "../../lib/useOnlineStatus";

export function AppLayout() {
  const { pathname } = useLocation();
  const online = useOnlineStatus();

  return (
    <div className="min-h-dvh bg-bg pb-[calc(64px+env(safe-area-inset-bottom))]">
      {!online && (
        <div
          role="status"
          className="sticky top-0 z-40 border-b border-warn/20 bg-warn-dim px-4 py-2 text-center text-[12px] font-medium text-warn"
        >
          You&apos;re offline. Attendance changes can&apos;t be saved right now.
        </div>
      )}
      {/* Subtle entrance per navigation — runs after the route swaps,
          never delays navigation itself. Constrained to the same column
          as the bottom nav so desktop doesn't stretch full-bleed. */}
      <div key={pathname} className="nb-page-enter mx-auto w-full max-w-lg">
        <Outlet />
      </div>
      <BottomNav />
    </div>
  );
}
