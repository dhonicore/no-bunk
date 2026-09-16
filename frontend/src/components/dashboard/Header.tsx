import { formatDate, formatDay } from "../../lib/utils";

interface HeaderProps {
  userName: string;
  section: string;
  batch: string;
}

export function Header({ userName, section, batch }: HeaderProps) {
  const today = new Date();

  return (
    <header className="px-4 pt-5 pb-4">
      <div className="flex items-baseline justify-between">
        <div>
          <div className="font-display text-[11px] font-bold uppercase tracking-[0.18em] text-ink-faint">
            {formatDay(today)}
          </div>
          <h1 className="font-display text-[26px] font-bold tracking-[-0.03em] leading-tight text-ink mt-0.5">
            {userName}
          </h1>
        </div>
        <div className="text-right">
          <div className="font-display text-[11px] font-semibold uppercase tracking-[0.08em] text-ink-muted">
            {section}{batch ? `-${batch}` : ""}
          </div>
          <div className="font-body text-[12px] text-ink-faint mt-0.5">
            {formatDate(today)}
          </div>
        </div>
      </div>
    </header>
  );
}
