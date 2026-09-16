import { Outlet } from "react-router-dom";
import { BottomNav } from "../dashboard/BottomNav";

export function AppLayout() {
  return (
    <div className="min-h-dvh bg-bg pb-20">
      <Outlet />
      <BottomNav />
    </div>
  );
}
