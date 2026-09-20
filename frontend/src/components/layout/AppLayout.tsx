import { Outlet } from "react-router-dom";
import { BottomNav } from "../dashboard/BottomNav";

export function AppLayout() {
  return (
    <div className="min-h-dvh bg-bg pb-[calc(56px+env(safe-area-inset-bottom))]">
      <Outlet />
      <BottomNav />
    </div>
  );
}
