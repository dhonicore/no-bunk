import type { ReactNode, ButtonHTMLAttributes } from "react";
import { cn } from "../../lib/utils";

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  children: ReactNode;
  variant?: "default" | "primary" | "ghost";
  size?: "sm" | "md" | "lg";
}

export function Button({
  children,
  variant = "default",
  size = "md",
  className,
  ...props
}: ButtonProps) {
  const sizeClasses = {
    sm: "px-3 py-1.5 text-[11px]",
    md: "px-4 py-2.5 text-[13px]",
    lg: "px-6 py-3 text-[14px]",
  };

  const variantClasses = {
    default: "nb-btn",
    primary: "nb-btn nb-btn-primary",
    ghost: "nb-btn bg-transparent border-transparent shadow-none hover:bg-gray-100",
  };

  return (
    <button
      className={cn(variantClasses[variant], sizeClasses[size], className)}
      {...props}
    >
      {children}
    </button>
  );
}
