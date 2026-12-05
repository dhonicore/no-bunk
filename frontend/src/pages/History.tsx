import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { Check, X } from "lucide-react";
import {
  fetchTodayForecast,
  fetchSemesterForecast,
  fetchBaselines,
  recordAttendance,
  deleteAttendance,
  attendanceErrorMessage,
} from "../lib/api";
import { useCachedQuery, invalidateCache, invalidateCacheStartingWith } from "../lib/useCachedQuery";
import { useTapFeedback, useActionGate } from "../lib/interaction";
import { cn, formatTime } from "../lib/utils";
import { useDocumentTitle } from "../lib/useDocumentTitle";
import {
  useTodayISO,
  addDaysISO,
  isValidISODate,
  prettyDay,
} from "../lib/utils";
import type { TodayForecastResponse, TodayForecastClass } from "../types";

const STRIP_DAYS = 30;

const fetcherSemesterForecast = () => fetchSemesterForecast();

function weekdayShort(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { weekday: "short" });
}

function dayNumber(iso: string): string {
  return String(Number(iso.split("-")[2]));
}

interface SessionGroup {
  subject_id: string;
  subject_name: string;
  is_lab: boolean;
  sessions: { start_time: string; end_time: string; room: string }[];
  recorded_status: "present" | "absent" | null;
}

/**
 * Group a day's sessions by subject. Records are keyed
 * (user, subject, date) — one row per subject per day — so a subject
 * with two sessions on one day (e.g. Friday Java) gets ONE markable row.
 * Separate rows would share a single record and marking one would
 * silently flip the other. Session detail lines preserve times/rooms.
 */
function groupSessions(classes: TodayForecastClass[]): SessionGroup[] {
  const order: string[] = [];
  const groups = new Map<string, SessionGroup>();
  for (const c of classes) {
    let g = groups.get(c.subject_id);
    if (!g) {
      g = {
        subject_id: c.subject_id,
        subject_name: c.subject_name,
        is_lab: c.is_lab,
        sessions: [],
        // recorded_status comes from a per-subject map server-side, so
        // every row of a group carries the identical value.
        recorded_status: c.recorded_status ?? null,
      };
      groups.set(c.subject_id, g);
      order.push(c.subject_id);
    }
    if (c.is_lab) g.is_lab = true;
    g.sessions.push({ start_time: c.start_time, end_time: c.end_time, room: c.room });
  }
  return order.map((id) => groups.get(id) as SessionGroup);
}

function sessionLine(s: { start_time: string; end_time: string; room: string }): string {
  const time = `${formatTime(s.start_time)}–${formatTime(s.end_time)}`;
  return [time, s.room || null].filter(Boolean).join(" · ");
}

type SessionState = "present" | "absent" | null;

interface EditWindow {
  mode: "none" | "inclusive" | "before_created" | "blocked";
  editableFrom: string | null;
}

/** Canonical backend boundary: covered when the selected day is before the
 * first editable date. `blocked` means no date is editable. */
function isCovered(window: EditWindow | undefined, selected: string): boolean {
  if (!window) return false;
  if (window.mode === "blocked") return true;
  if (window.mode === "none") return false;
  // inclusive / before_created: a missing boundary is malformed data, so
  // fail closed rather than enabling an edit the backend may reject.
  if (window.editableFrom === null) return true;
  return selected < window.editableFrom;
}

function HistoryRow({
  group,
  state,
  saving,
  undoing,
  covered,
  blocked,
  baselineUnknown,
  stale,
  onSave,
}: {
  group: SessionGroup;
  state: SessionState;
  saving: boolean;
  undoing: boolean;
  /** True when this day is already represented by the onboarding baseline. */
  covered: boolean;
  /** True when the baseline has no usable coverage date (legacy data). */
  blocked: boolean;
  /** True while the baseline cutoff query is loading or failed. */
  baselineUnknown: boolean;
  /** True when the last refresh failed and the shown day may be outdated. */
  stale: boolean;
  onSave: (subjectId: string, status: "present" | "absent") => void;
}) {
  const sid = group.subject_id;
  return (
    <div className="px-4 py-3.5">
      <div className="flex items-start justify-between gap-3">
        <div className="min-w-0 flex-1">
          <span className="text-[14px] font-semibold text-ink leading-tight">
            {group.subject_name}
            {group.is_lab && (
              <span className="ml-1.5 text-[10px] font-medium text-ink-faint">
                Lab
              </span>
            )}
          </span>
          {group.sessions.map((s, i) => (
            <span
              key={`${s.start_time}-${i}`}
              className="text-[11px] text-ink-faint block leading-tight mt-0.5 tabular-nums"
            >
              {sessionLine(s)}
            </span>
          ))}
        </div>
        <span
          className={cn(
            "text-[11px] font-semibold flex-shrink-0 flex items-center gap-1 pt-0.5",
            state === "present"
              ? "text-safe"
              : state === "absent"
                ? "text-danger"
                : "text-ink-faint",
          )}
        >
          {baselineUnknown ? (
            <span className="text-ink-faint">Checking baseline…</span>
          ) : stale ? (
            <span className="text-warn">Reconnecting…</span>
          ) : blocked ? (
            <span className="text-ink-faint">Baseline incomplete</span>
          ) : covered ? (
            <span className="text-ink-faint">In baseline</span>
          ) : saving ? (
            <span role="status" className="flex items-center gap-1.5">
              <span className="h-1.5 w-1.5 rounded-full bg-ink-muted animate-pulse" />
              {undoing ? "Undoing…" : "Saving…"}
            </span>
          ) : state === "present" ? (
            <>
              <Check size={13} strokeWidth={2.5} aria-hidden="true" />
              Present
            </>
          ) : state === "absent" ? (
            <>
              <X size={13} strokeWidth={2.5} aria-hidden="true" />
              Absent
            </>
          ) : (
            "Unmarked"
          )}
        </span>
      </div>

      <div className="mt-3 grid grid-cols-2 gap-2" role="group" aria-label={`Attendance for ${group.subject_name}`}>
        {(["present", "absent"] as const).map((s) => {
          const label = s === "present" ? "Present" : "Absent";
          const active = state === s;
          const busy = saving && active;
          return (
            <button
              key={s}
              type="button"
              onClick={() => onSave(sid, s)}
              disabled={saving || covered || blocked || baselineUnknown || stale}
              aria-pressed={active}
              aria-label={`${label} ${group.subject_name}`}
              className={cn(
                "nb-pressable nb-focusable min-h-11 rounded-xl border px-3 text-[12px] font-semibold",
                active && s === "present" && "border-safe/30 bg-safe-dim text-safe",
                active && s === "absent" && "border-danger/30 bg-danger-dim text-danger",
                !active && "border-border bg-transparent text-ink-muted hover:border-ink-faint hover:text-ink",
                saving && !active && "opacity-50 pointer-events-none",
                (covered || blocked || baselineUnknown || stale) && "opacity-40 pointer-events-none",
              )}
            >
              {busy ? "…" : label}
            </button>
          );
        })}
      </div>

      {baselineUnknown ? (
        <p className="mt-2 text-[11px] text-ink-faint">
          Checking your onboarding baseline before enabling edits.
        </p>
      ) : stale ? (
        <p className="mt-2 text-[11px] text-warn">
          This day couldn&apos;t be refreshed. Editing is paused until the latest state loads.
        </p>
      ) : blocked ? (
        <p className="mt-2 text-[11px] text-ink-faint">
          This subject&apos;s baseline has no coverage date. Editing is unavailable.
        </p>
      ) : covered ? (
        <p className="mt-2 text-[11px] text-ink-faint">
          Included in your onboarding baseline. Per-class edits start after it.
        </p>
      ) : state && !saving ? (
        <p className="mt-2 text-[11px] text-ink-faint">
          Marked {state}. Tap it again to undo.
        </p>
      ) : null}
    </div>
  );
}

function HistoryGroups({
  groups,
  local,
  savingIds,
  selected,
  editWindows,
  baselineReady,
  stale,
  onSave,
}: {
  groups: SessionGroup[];
  local: Record<string, "present" | "absent" | null>;
  savingIds: Record<string, true>;
  selected: string;
  editWindows: Record<string, EditWindow>;
  baselineReady: boolean;
  stale: boolean;
  onSave: (subjectId: string, status: "present" | "absent") => void;
}) {
  return (
    <>
      {groups.map((g) => {
        // Local optimism wins while its key exists — a null value is an
        // explicit undo marker, NOT missing data (hence hasOwn, not ??).
        const state: SessionState = Object.hasOwn(local, g.subject_id)
          ? local[g.subject_id]
          : (g.recorded_status ?? null);
        const saving = savingIds[g.subject_id] === true;
        // Undoing = saving with nothing selected: the previous confirmed
        // state is known (server still holds it), so name the action.
        const undoing = saving && state === null && g.recorded_status != null;
        const window = editWindows[g.subject_id];
        const covered = isCovered(window, selected);
        const blocked = window?.mode === "blocked";
        return (
          <HistoryRow
            key={g.subject_id}
            group={g}
            state={state}
            saving={saving}
            undoing={undoing}
            covered={covered}
            blocked={blocked}
            baselineUnknown={!baselineReady}
            stale={stale}
            onSave={onSave}
          />
        );
      })}
    </>
  );
}

export function History() {
  useDocumentTitle("History");
  const [params, setParams] = useSearchParams();
  const acknowledge = useTapFeedback();
  const {
    begin: beginAction,
    isCurrent: isActionCurrent,
    end: endAction,
    resetEpoch: resetActionEpoch,
  } = useActionGate();

  const todayISO = useTodayISO();
  const yesterdayISO = addDaysISO(todayISO, -1);

  // Semester bounds clamp the strip (and the deep link) so history never
  // offers dates the engine has no semester for. Shared cache key with
  // the dashboard, so this is usually already warm.
  const semQuery = useCachedQuery("semester-forecast", fetcherSemesterForecast);
  // The aggregate onboarding baseline covers every class through its
  // per-subject as_of_date. The write path rejects per-class edits inside
  // that window, so History must know the cutoffs before enabling a button.
  const baselineQuery = useCachedQuery("attendance-baseline", fetchBaselines);
  const baselineReady = baselineQuery.data !== null && !baselineQuery.error;
  const semStart = semQuery.data?.semester?.start_date ?? null;
  const windowStart = addDaysISO(todayISO, -STRIP_DAYS);
  const rawMin = semStart && semStart > windowStart ? semStart : windowStart;
  // A semester starting in the future must not empty the strip: keep the
  // lower bound at or before yesterday so the clamp can never ping-pong.
  const minISO = rawMin > yesterdayISO ? windowStart : rawMin;

  const coerceParam = useCallback(
    (raw: string | null): string => {
      if (isValidISODate(raw) && raw <= todayISO) return raw;
      return yesterdayISO;
    },
    [todayISO, yesterdayISO],
  );

  const [selected, setSelected] = useState<string>(() => coerceParam(params.get("date")));
  const appliedParam = useRef<string | null>(null);

  // Follow deep links (?date=) without fighting strip taps.
  useEffect(() => {
    const q = params.get("date");
    if (q !== appliedParam.current) {
      appliedParam.current = q;
      setSelected(coerceParam(q));
    }
  }, [params, coerceParam]);
  const select = (iso: string) => {
    appliedParam.current = iso;
    setSelected(iso);
    // Keep the URL truthful so deep links and back-button work; the
    // follow-effect below then sees q === applied and stays put.
    setParams({ date: iso }, { replace: true, preventScrollReset: true });
  };

  // Clamp once bounds arrive; keep future dates out entirely. minISO is
  // bounded to <= yesterdayISO, so these cases are disjoint and a single
  // step settles — the effect cannot oscillate between two bounds.
  useEffect(() => {
    if (selected < minISO) setSelected(minISO);
    else if (selected > todayISO) setSelected(yesterdayISO);
  }, [selected, minISO, todayISO, yesterdayISO]);

  const days = useMemo(() => {
    const list: string[] = [];
    let d = minISO;
    while (d <= yesterdayISO) {
      list.push(d);
      d = addDaysISO(d, 1);
    }
    return list;
  }, [minISO, yesterdayISO]);

  const fetcher = useCallback(() => fetchTodayForecast(selected), [selected]);
  const dayQuery = useCachedQuery(`history-day:${selected}`, fetcher);
  // A key change reuses the hook: only trust payloads stamped with the
  // selected date so the previous day never flashes as the new one.
  const day: TodayForecastResponse | null =
    dayQuery.data && dayQuery.data.date === selected ? dayQuery.data : null;

  const groups = useMemo(
    () => (day ? groupSessions(day.classes) : []),
    [day],
  );

  const editWindows = useMemo(() => {
    const map: Record<string, EditWindow> = {};
    for (const b of baselineQuery.data?.baselines ?? []) {
      if (!b.subject_id) continue;
      // Prefer the backend's canonical window. The fallback only covers a
      // rolling deploy where an older backend has not shipped the fields:
      // an as_of_date is safe to interpret; a legacy NULL is not (its
      // created_at/timezone rule lives in the backend), so fail closed.
      const mode =
        b.edit_mode ?? (b.as_of_date ? "inclusive" : "blocked");
      const editableFrom =
        b.editable_from ??
        (b.as_of_date ? addDaysISO(b.as_of_date, 1) : null);
      map[b.subject_id] = { mode, editableFrom };
    }
    return map;
  }, [baselineQuery.data]);

  // null-valued keys are explicit undo markers (see hasOwn merge in
  // HistoryGroups): they mean "unmarked on purpose", not "unknown".
  const [local, setLocal] = useState<Record<string, "present" | "absent" | null>>({});
  // Per-subject in-flight state, matching Home. A single savingId would
  // lose the first row's indicator when two subjects are marked quickly.
  const [savingIds, setSavingIds] = useState<Record<string, true>>({});
  const [saveError, setSaveError] = useState<string | null>(null);

  useEffect(() => {
    setLocal({});
    setSavingIds({});
    setSaveError(null);
    // A response for the previous date must never mutate the new date's
    // optimism or saving indicators.
    resetActionEpoch();
  }, [selected, resetActionEpoch]);

  // NOTE: arrivals deliberately do NOT clear local optimism. The local
  // value always equals the latest tap, and server data only ever lags
  // it — wiping on arrival flashes stale states (and breaks confirmed
  // saves when a refetch returns older data). Revert happens only on
  // failure, day switch, or remount. Multi-tab divergence resolves on
  // the next date switch or reload.

  // Current effective status for one subject (local optimism first).
  const effectiveStatus = useCallback(
    (subjectId: string): SessionState => {
      const server =
        day?.classes.find((c) => c.subject_id === subjectId)?.recorded_status ?? null;
      return Object.hasOwn(local, subjectId) ? local[subjectId] : server;
    },
    [day, local],
  );

  const handleSave = useCallback(
    async (subjectId: string, status: "present" | "absent") => {
      // Tapping the active status undoes the mark instead of re-marking.
      // One control per shared record, so a grouped multi-session row can
      // never delete one session's attendance but keep another's: there
      // is only ever a single record to remove.
      // Defense in depth: the row disables this action, but a stale render
      // must never send a write the backend will reject as baseline-covered.
      if (!baselineReady) return;
      if (dayQuery.stale) return;
      if (isCovered(editWindows[subjectId], selected)) return;
      // Synchronous gate: duplicate taps and stale-date responses are
      // rejected before React has re-rendered the disabled state.
      const token = beginAction(`${selected}:${subjectId}`);
      if (!token) return;
      const undoing = effectiveStatus(subjectId) === status;
      // Acknowledge the tap now, not after the network round-trip. Undo is
      // neutral; Present/Absent keep their distinct restrained tones.
      acknowledge(undoing ? "neutral" : status);
      setLocal((prev) => ({ ...prev, [subjectId]: undoing ? null : status }));
      setSavingIds((prev) => ({ ...prev, [subjectId]: true }));
      setSaveError(null);
      try {
        if (undoing) {
          await deleteAttendance(subjectId, selected);
        } else {
          await recordAttendance(subjectId, selected, status);
        }
        invalidateCacheStartingWith("home");
        invalidateCacheStartingWith("dashboard");
        invalidateCacheStartingWith("today-forecast");
        invalidateCacheStartingWith("semester-forecast");
        invalidateCacheStartingWith("upcoming-forecast");
        invalidateCache(`history-day:${selected}`);
        if (isActionCurrent(token)) dayQuery.refetch();
      } catch (err) {
        // The server still holds the pre-tap state (the failed write
        // changed nothing), so dropping the local entry restores the
        // last confirmed status — for undo and mark alike.
        if (isActionCurrent(token)) {
          setLocal((prev) => {
            const next = { ...prev };
            delete next[subjectId];
            return next;
          });
          setSaveError(attendanceErrorMessage(err, undoing ? "undo" : "save"));
          dayQuery.refetch();
        }
      } finally {
        if (isActionCurrent(token)) {
          setSavingIds((prev) => {
            const next = { ...prev };
            delete next[subjectId];
            return next;
          });
        }
        endAction(token);
      }
    },
    [selected, acknowledge, beginAction, isActionCurrent, endAction, dayQuery, effectiveStatus, baselineReady, editWindows],  );

  const selectedRef = useRef<HTMLButtonElement | null>(null);
  useEffect(() => {
    // Guarded: jsdom and very old browsers lack scrollIntoView.
    selectedRef.current?.scrollIntoView?.({ block: "nearest", inline: "center" });
  }, [selected, days.length]);

  const coveredCount = groups.filter((g) => {
    const window = editWindows[g.subject_id];
    return window?.mode !== "blocked" && isCovered(window, selected);
  }).length;
  const markedCount = groups.filter((g) => {
    const state = Object.hasOwn(local, g.subject_id)
      ? local[g.subject_id]
      : g.recorded_status;
    return state !== null;
  }).length;

  return (
    <div>
      <header className="px-4 pt-5 pb-3">
        <h1 className="font-display text-[27px] font-semibold tracking-[-0.025em] leading-tight text-ink">
          History
        </h1>
        <p className="text-[12px] text-ink-faint mt-1">
          Mark forgotten classes and fix mistakes.
        </p>
      </header>

      <section className="mb-4 mt-1" aria-label="Past days">
        <div className="flex gap-2 overflow-x-auto px-4 pb-1 [-ms-overflow-style:none] [scrollbar-width:none] [&::-webkit-scrollbar]:hidden">
          {days.map((iso) => {
            const active = iso === selected;
            return (
              <button
                key={iso}
                type="button"
                ref={active ? selectedRef : undefined}
                onClick={() => select(iso)}
                aria-pressed={active}
                aria-label={prettyDay(iso)}
                title={prettyDay(iso)}
                className={cn(
                  "nb-pressable nb-focusable flex min-h-14 min-w-14 flex-shrink-0 flex-col items-center justify-center gap-0.5 rounded-xl border px-1",
                  active
                    ? "border-accent bg-accent text-accent-ink"
                    : "border-border bg-transparent text-ink-muted hover:border-ink-faint hover:text-ink",
                )}
              >
                <span className="text-[10px] font-semibold uppercase tracking-wide">
                  {weekdayShort(iso)}
                </span>
                <span className="text-[15px] font-semibold tabular-nums leading-none">
                  {dayNumber(iso)}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      <section className="px-4 mb-6">
        <div className="mb-3 flex items-end justify-between gap-3 px-0.5">
          <div className="min-w-0">
            <h2 className="text-[15px] font-semibold text-ink leading-tight">
              {prettyDay(selected)}
            </h2>
            <p className="text-[11px] text-ink-faint mt-0.5 tabular-nums">
              {selected === yesterdayISO ? "Yesterday · " : ""}
              {groups.length} session{groups.length === 1 ? "" : "s"} · {markedCount} marked
              {coveredCount > 0 ? ` · ${coveredCount} in baseline` : ""}
            </p>
          </div>
        </div>

        {dayQuery.stale && (
          <p role="status" className="nb-fade text-[12px] font-medium text-warn mb-2 px-0.5">
            Showing last known data.{" "}
            <button
              type="button"
              onClick={() => dayQuery.refetch()}
              className="nb-focusable underline underline-offset-2"
            >
              Retry
            </button>
          </p>
        )}

        {saveError && (
          <p role="alert" className="nb-fade text-[12px] font-medium text-danger mb-2 px-0.5">
            {saveError}
          </p>
        )}

        {baselineQuery.error && (
          <p role="alert" className="nb-fade text-[12px] font-medium text-danger mb-2 px-0.5">
            Couldn&apos;t check baseline coverage.{" "}
            <button
              type="button"
              onClick={() => baselineQuery.refetch()}
              className="nb-focusable underline underline-offset-2"
            >
              Retry
            </button>
          </p>
        )}

        {!day && dayQuery.error ? (
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="text-[15px] font-semibold text-ink mb-1">
              Couldn&apos;t load this day.
            </p>
            <p className="text-[13px] text-ink-faint mb-4">{dayQuery.error}</p>
            <button
              onClick={() => dayQuery.refetch()}
              className="nb-btn nb-focusable nb-btn-primary px-6 text-[13px]"
            >
              Retry
            </button>
          </div>
        ) : !day ? (
          <div
            className="nb-card-static nb-divide overflow-hidden"
            aria-busy="true"
            aria-label="Loading sessions"
          >
            {[0, 1, 2].map((i) => (
              <div key={i} className="px-4 py-4">
                <div className="h-3 w-2/5 rounded bg-surface-elevated animate-pulse mb-2" />
                <div className="h-3 w-3/5 rounded bg-surface-elevated animate-pulse" />
              </div>
            ))}
          </div>
        ) : day.is_holiday ? (
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="text-[15px] font-semibold text-ink mb-1">Holiday</p>
            <p className="text-[13px] text-ink-faint">No classes to mark.</p>
          </div>
        ) : day.is_blackout ? (
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="text-[15px] font-semibold text-ink mb-1">
              {day.blackout_title ?? "No classes"}
            </p>
            <p className="text-[13px] text-ink-faint">No classes to mark.</p>
          </div>
        ) : day.classes.length === 0 ? (
          <div className="nb-card-static px-5 py-8 text-center">
            <p className="text-[15px] font-semibold text-ink mb-1">No sessions</p>
            <p className="text-[13px] text-ink-faint">
              Nothing scheduled for your section and batch.
            </p>
          </div>
        ) : (
          <div key={selected} className="nb-fade">
            {day.is_override && day.effective_day && (
              <p className="text-[12px] text-warn px-0.5 mb-2 capitalize">
                {day.effective_day} timetable
              </p>
            )}
            <div className="nb-card-static nb-divide overflow-hidden">
              <HistoryGroups
                groups={groups}
                local={local}
                savingIds={savingIds}
                selected={selected}
                editWindows={editWindows}
                baselineReady={baselineReady}
                stale={dayQuery.stale}
                onSave={handleSave}
              />
            </div>
          </div>
        )}

        <p className="text-[11px] text-ink-faint mt-4 px-0.5">
          Sessions follow the current timetable.
        </p>
      </section>
    </div>
  );
}
