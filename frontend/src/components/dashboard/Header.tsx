import { formatDate } from "../../lib/utils";

interface HeaderProps {
  userName: string;
  section: string;
  batch: string;
}

export function Header({ userName, section, batch }: HeaderProps) {
  const today = new Date();
  const firstName = userName.trim().split(/\s+/)[0] || "there";
  const cohort = [section, batch].filter(Boolean).join(" · ");

  return (
    <header className="px-4 pt-5 pb-4 flex items-start justify-between gap-4">
      <div className="min-w-0">
        <p className="text-[12px] font-medium text-ink-faint mb-1">
          {formatDate(today)}
        </p>
        <h1 className="font-display text-[25px] font-semibold tracking-[-0.025em] leading-tight text-ink truncate">
          Hi, {firstName}
        </h1>
      </div>
      {cohort && (
        <span className="pt-1 text-[12px] font-medium text-ink-muted tabular-nums flex-shrink-0">
          {cohort}
        </span>
      )}
    </header>
  );
}
