import { cn } from "../../lib/utils";

interface StatBoxProps {
  label: string;
  value: string | number;
  accent?: "default" | "safe" | "danger" | "warn";
  className?: string;
}

const accentColors = {
  default: "text-ink",
  safe: "text-safe",
  danger: "text-danger",
  warn: "text-warn",
};

export function StatBox({ label, value, accent = "default", className }: StatBoxProps) {
  return (
    <div className={cn("nb-card-static p-3", className)}>
      <div className="font-display text-[10px] font-semibold uppercase tracking-[0.1em] text-ink-muted mb-1">
        {label}
      </div>
      <div className={cn("font-display text-2xl font-bold tracking-tight", accentColors[accent])}>
        {value}
      </div>
    </div>
  );
}
