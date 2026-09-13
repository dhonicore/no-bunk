import type { ReactNode } from "react";
import { cn } from "../../lib/utils";
import type { AttendanceStatus } from "../../types";

interface BadgeProps {
  children: ReactNode;
  variant?: AttendanceStatus | "default";
  className?: string;
}

const variantStyles: Record<string, string> = {
  safe: "nb-badge-safe",
  danger: "nb-badge-danger",
  warn: "nb-badge-warn",
  default: "bg-gray-100 text-ink border-border",
};

export function Badge({ children, variant = "default", className }: BadgeProps) {
  return (
    <span className={cn("nb-badge", variantStyles[variant], className)}>
      {children}
    </span>
  );
}
