import { formatDate, formatDay } from "../../lib/utils";

interface HeaderProps {
  userName: string;
  section: string;
  batch: string;
}

export function Header({ userName, section, batch }: HeaderProps) {
  const today = new Date();

  return (
    <header className="px-5 pt-6 pb-5">
      <div className="flex items-baseline justify-between">
        <div>
          <div className="text-[12px] text-ink-faint mb-0.5">
            {formatDay(today)}
          </div>
          <h1 className="text-[28px] font-bold tracking-[-0.02em] leading-tight text-ink">
            {userName}
          </h1>
        </div>
        <div className="text-right">
          <div className="text-[13px] font-medium text-ink-muted">
            {section}{batch ? `-${batch}` : ""}
          </div>
          <div className="text-[12px] text-ink-faint mt-0.5">
            {formatDate(today)}
          </div>
        </div>
      </div>
    </header>
  );
}
