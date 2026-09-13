import { Home } from "lucide-react";

export function BottomNav() {
  return (
    <nav className="fixed bottom-0 left-0 right-0 bg-surface border-t-2 border-border z-50">
      <div className="max-w-lg mx-auto flex items-center justify-center px-4 py-3">
        <div className="flex items-center gap-2 text-ink">
          <Home size={18} strokeWidth={2.5} />
          <span className="font-display text-[12px] font-bold uppercase tracking-[0.12em]">
            Home
          </span>
        </div>
      </div>
    </nav>
  );
}
