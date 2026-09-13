import { useState, useEffect } from "react";
import { fetchUpcoming } from "../../lib/api";
import { cn } from "../../lib/utils";
import type { UpcomingItem } from "../../types";

const SEMESTER_ID = "a0000000-0000-0000-0000-000000000001";
const DISPLAY_LIMIT = 5;

function formatEventDate(dateStr: string): string {
  const date = new Date(dateStr + "T00:00:00");
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric" });
}

function getDaysUntil(dateStr: string): number {
  const now = new Date();
  now.setHours(0, 0, 0, 0);
  const target = new Date(dateStr + "T00:00:00");
  return Math.ceil((target.getTime() - now.getTime()) / (1000 * 60 * 60 * 24));
}

const typeLabels: Record<string, string> = {
  exam: "IAT",
  holiday: "Holiday",
  event: "Event",
};

function formatTitle(item: UpcomingItem): string {
  if (item.end_date && item.type === "exam") {
    return `${item.title} (${formatEventDate(item.date)}–${formatEventDate(item.end_date)})`;
  }
  return item.title;
}

export function UpcomingEvents() {
  const [items, setItems] = useState<UpcomingItem[]>([]);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    fetchUpcoming(SEMESTER_ID)
      .then((res) => {
        if (!cancelled) setItems(res.items);
      })
      .catch(() => {
        if (!cancelled) setItems([]);
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, []);

  const visible = items.slice(0, DISPLAY_LIMIT);

  return (
    <section className="px-4 mb-6">
      <h2 className="font-display text-[11px] font-bold uppercase tracking-[0.15em] text-ink-faint mb-3">
        Upcoming
      </h2>

      {loading ? (
        <div className="nb-card-static px-5 py-6 text-center">
          <p className="font-body text-[13px] text-ink-faint animate-pulse">Loading...</p>
        </div>
      ) : visible.length === 0 ? (
        <div className="nb-card-static px-5 py-6 text-center">
          <p className="font-body text-[13px] text-ink-faint">Nothing coming up.</p>
        </div>
      ) : (
        <div className="flex flex-col gap-2">
          {visible.map((item, i) => {
            const days = getDaysUntil(item.date);
            return (
              <div
                key={`${item.date}-${i}`}
                className="nb-card-static px-4 py-3 flex items-center gap-3"
              >
                <div className="font-display text-[11px] font-bold uppercase tracking-[0.06em] text-ink-faint w-12 flex-shrink-0">
                  {typeLabels[item.type]}
                </div>
                <div className="flex-1 min-w-0">
                  <div className="font-display text-[13px] font-semibold text-ink truncate">
                    {formatTitle(item)}
                  </div>
                </div>
                <div className="flex items-center gap-3 flex-shrink-0">
                  <span className="font-body text-[12px] text-ink-faint">
                    {formatEventDate(item.date)}
                  </span>
                  <span
                    className={cn(
                      "font-display text-[12px] font-bold min-w-[32px] text-right",
                      days <= 3 ? "text-danger" : days <= 7 ? "text-warn" : "text-ink-muted"
                    )}
                  >
                    {days === 0 ? "Today" : `${days}d`}
                  </span>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
