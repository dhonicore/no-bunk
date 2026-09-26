"""
Semester context service.

The ONLY bridge between Supabase rows and the pure engine in
app.services.attendance.

Responsibilities:
  - Fetch semester config, timetable entries, holidays, overrides,
    events, and subjects for one semester.
  - Normalize Supabase ISO strings to datetime.date objects.
  - Derive exam/event blackout dates (via the engine).
  - Delegate ALL counting and ALL math to the engine — no formulas here.

Routes must use load_semester_context() instead of re-implementing
fetch/normalize/count loops (the old attendance.py + onboarding.py
loops are consolidated here).

In-process TTL cache
--------------------
Semester config (entries, holidays, overrides, events, subjects) is
immutable during a semester.  A lightweight process-level cache avoids
re-querying Supabase for the same semester on every HTTP request.
Cache is keyed by semester_id and expires after _CACHE_TTL seconds.
A manual ``invalidate_semester_cache()`` is provided for write routes
that mutate semester data (e.g. override/holiday CRUD).
"""

import threading as _threading
import time as _time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import date as _date
from datetime import timedelta as _timedelta

import httpx

from app.services import attendance as engine


# ── In-process TTL cache for SemesterContext ─────────────────────
_CACHE_TTL = 60  # seconds — safe default for a single Render instance

_ctx_cache: dict[str, tuple[float, "SemesterContext"]] = {}
# Per-semester lock: prevents the thundering herd where N parallel
# requests all miss the cache and each fires 6 queries.
_ctx_loading: dict[str, _threading.Event] = {}
_ctx_lock = _threading.Lock()


def _cache_get(semester_id: str) -> "SemesterContext | None":
    entry = _ctx_cache.get(semester_id)
    if entry is None:
        return None
    ts, ctx = entry
    if _time.monotonic() - ts >= _CACHE_TTL:
        _ctx_cache.pop(semester_id, None)
        return None
    return ctx


def _cache_set(semester_id: str, ctx: "SemesterContext") -> None:
    _ctx_cache[semester_id] = (_time.monotonic(), ctx)


def invalidate_semester_cache(semester_id: str | None = None) -> None:
    """Drop cached context so the next request re-fetches from DB.

    Called by write routes (overrides, holidays, events, timetable CRUD)
    after they mutate semester-scoped data.  Pass semester_id to evict
    a single entry; omit it to clear the entire cache.
    """
    if semester_id is None:
        _ctx_cache.clear()
        _ctx_loading.clear()
    else:
        _ctx_cache.pop(semester_id, None)
        _ctx_loading.pop(semester_id, None)


def _to_date(value):
    if value is None:
        return None
    if isinstance(value, str):
        return _date.fromisoformat(value)
    return value


@dataclass
class SemesterContext:
    """Normalized, engine-ready snapshot of one semester's schedule inputs."""

    semester_id: str
    start_date: _date
    end_date: _date
    entries: list = field(default_factory=list)
    holidays: list = field(default_factory=list)
    overrides: list = field(default_factory=list)
    events: list = field(default_factory=list)
    blackout_dates: set = field(default_factory=set)
    subjects: list = field(default_factory=list)
    subject_map: dict = field(default_factory=dict)

    def sessions_between(self, start, end, section: str, batch: str | None):
        """All attendance-bearing sessions in [start, end] via the engine."""
        return engine.generate_schedule_range(
            start_date=start,
            end_date=end,
            entries=self.entries,
            holidays=self.holidays,
            overrides=self.overrides,
            section=section,
            batch=batch,
            subject_map=self.subject_map,
            blackout_dates=self.blackout_dates,
        )

    def past_counts(self, section: str, batch: str | None, through: _date) -> dict:
        """Scheduled sessions per subject_id from semester start → through."""
        through = _to_date(through)
        if through is None or through < self.start_date:
            return {s["id"]: 0 for s in self.subjects}
        sessions = self.sessions_between(self.start_date, through, section, batch)
        counts = engine.count_sessions_by_subject(sessions)
        return {s["id"]: counts.get(s["id"], 0) for s in self.subjects}

    def remaining_counts(self, section: str, batch: str | None, after: _date) -> dict:
        """
        Scheduled sessions per subject_id AFTER `after` (exclusive)
        through semester end. `after` is normally today: classes already
        conducted today are history, future sessions are the buffer.

        Attendance is continuous across the entire semester — phases only
        change the target percentage, not the attendance window.
        """
        after = _to_date(after)
        start = (after + _timedelta(days=1)) if after else self.start_date
        if start > self.end_date:
            return {s["id"]: 0 for s in self.subjects}
        sessions = self.sessions_between(start, self.end_date, section, batch)
        counts = engine.count_sessions_by_subject(sessions)
        return {s["id"]: counts.get(s["id"], 0) for s in self.subjects}

    def remaining_sessions(self, section: str, batch: str | None, after: _date) -> list:
        """Ordered future sessions AFTER `after` (exclusive) → semester end."""
        after = _to_date(after)
        start = (after + _timedelta(days=1)) if after else self.start_date
        if start > self.end_date:
            return []
        return self.sessions_between(start, self.end_date, section, batch)


def load_semester_context(db, semester_id: str) -> SemesterContext:
    """
    Fetch + normalize everything the schedule engine needs.

    Uses an in-process TTL cache for immutable semester config data
    (entries, holidays, overrides, events, subjects).  The cache is
    safe because these tables never change mid-request for an active
    semester.  Call ``invalidate_semester_cache()`` from write routes
    to keep it fresh after mutations.

    Raises ValueError when the semester does not exist.
    Missing optional tables/rows degrade to empty lists (never crash).

    Concurrent requests for the same semester while the cache is cold
    are serialized: one thread performs the DB load while others wait
    for the result (thundering-herd protection).
    """
    cached = _cache_get(semester_id)
    if cached is not None:
        return cached

    # ── Thundering-herd guard ───────────────────────────────
    # If another thread is already loading this semester, wait for
    # it instead of firing duplicate queries.
    i_am_loader = False
    loading_event: _threading.Event | None = None
    with _ctx_lock:
        # Double-check after acquiring the lock.
        cached = _cache_get(semester_id)
        if cached is not None:
            return cached
        # Check if another thread is already loading.
        existing = _ctx_loading.get(semester_id)
        if existing is not None:
            loading_event = existing
        else:
            loading_event = _threading.Event()
            _ctx_loading[semester_id] = loading_event
            i_am_loader = True

    if not i_am_loader:
        # Another thread is loading — wait for it.
        loading_event.wait()
        # The loader stores the result in the cache; return it.
        cached = _cache_get(semester_id)
        if cached is not None:
            return cached
        # If the loader raised, fall through and load ourselves.

    # ── We are the loader — fetch from DB ───────────────────
    try:
        return _load_semester_context_from_db(db, semester_id)
    finally:
        # Signal waiters and remove the loading sentinel.
        loading_event.set()
        with _ctx_lock:
            _ctx_loading.pop(semester_id, None)


def _load_semester_context_from_db(db, semester_id: str) -> SemesterContext:
    """Parallel DB load for semester context (6 independent reads).

    The first query (semester_config) validates the semester exists.
    The remaining 5 queries are fully independent and run concurrently.
    """
    sem_result = (
        db.table("semester_config")
        .select("start_date, end_date")
        .eq("id", semester_id)
        .execute()
    )
    if not sem_result.data:
        raise ValueError("Semester not found")
    sem = sem_result.data[0]

    # ── 5 independent reads in parallel ─────────────────────
    def _fetch_entries():
        try:
            return (
                db.table("timetable_entries").select("*").eq("semester_id", semester_id).execute().data
                or []
            )
        except Exception:
            return []

    def _fetch_holidays():
        for attempt in (1, 2):
            try:
                raw = (
                    db.table("holidays").select("date").eq("semester_id", semester_id).execute().data
                    or []
                )
                return [
                    {"date": _to_date(h.get("date"))}
                    for h in raw
                    if h.get("date") is not None
                ]
            except httpx.RequestError:
                if attempt == 2:
                    raise

    def _fetch_overrides():
        try:
            data = (
                db.table("timetable_overrides")
                .select("override_date, override_type, target_day_of_week, subject_id")
                .eq("semester_id", semester_id)
                .execute()
                .data
                or []
            )
            for o in data:
                if isinstance(o.get("override_date"), str):
                    o["override_date"] = _to_date(o["override_date"])
            return data
        except Exception:
            return []

    def _fetch_events():
        try:
            return (
                db.table("events")
                .select("title, date, category, notes")
                .eq("semester_id", semester_id)
                .execute()
                .data
                or []
            )
        except Exception:
            return []

    def _fetch_subjects():
        try:
            return (
                db.table("subjects")
                .select("id, name, is_lab")
                .eq("semester_id", semester_id)
                .execute()
                .data
                or []
            )
        except Exception:
            return []

    results = {}
    with ThreadPoolExecutor(max_workers=5) as pool:
        futures = {
            pool.submit(_fetch_entries): "entries",
            pool.submit(_fetch_holidays): "holidays",
            pool.submit(_fetch_overrides): "overrides",
            pool.submit(_fetch_events): "events",
            pool.submit(_fetch_subjects): "subjects",
        }
        for future in as_completed(futures):
            results[futures[future]] = future.result()

    entries = results["entries"]
    holidays = results["holidays"]
    overrides = results["overrides"]
    events = results["events"]
    subjects = results["subjects"]

    blackout_dates = engine.expand_event_blackouts(events)

    start_date = _to_date(sem.get("start_date"))
    # end_date is NOT NULL in the real schema; default to start_date when
    # absent (e.g. minimal test fixtures) so past counts still work.
    end_date = _to_date(sem.get("end_date")) or start_date

    ctx = SemesterContext(
        semester_id=semester_id,
        start_date=start_date,
        end_date=end_date,
        entries=entries,
        holidays=holidays,
        overrides=overrides,
        events=events,
        blackout_dates=blackout_dates,
        subjects=subjects,
        subject_map={s["id"]: s["name"] for s in subjects},
    )
    _cache_set(semester_id, ctx)
    return ctx


def load_attendance_totals(db, user_id: str, subject_ids: list) -> dict:
    """
    Per-subject (present, conducted) totals = baselines + records.

    Cancelled records are excluded. Returns {subject_id: {"present": int,
    "conducted": int}}. Same composition rule as the dashboard.

    The two DB reads (baselines + records) run in parallel.
    """
    totals = {sid: {"present": 0, "conducted": 0} for sid in subject_ids}

    def _fetch_baselines():
        try:
            return (
                db.table("attendance_baselines")
                .select("subject_id, conducted, present")
                .eq("user_id", user_id)
                .execute()
                .data
                or []
            )
        except Exception:
            return []

    def _fetch_records():
        try:
            return (
                db.table("attendance_records")
                .select("subject_id, status")
                .eq("user_id", user_id)
                .execute()
                .data
                or []
            )
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=2) as pool:
        baselines_future = pool.submit(_fetch_baselines)
        records_future = pool.submit(_fetch_records)
        baselines = baselines_future.result()
        records = records_future.result()

    for b in baselines:
        sid = b.get("subject_id")
        if sid in totals:
            totals[sid]["conducted"] += int(b.get("conducted", 0) or 0)
            totals[sid]["present"] += int(b.get("present", 0) or 0)

    for r in records:
        sid = r.get("subject_id")
        if sid not in totals:
            continue
        if r.get("status") == "cancelled":
            continue
        totals[sid]["conducted"] += 1
        if r.get("status") == "present":
            totals[sid]["present"] += 1

    return totals


def load_attendance_totals_and_today_status(
    db, user_id: str, subject_ids: list, today: str
) -> tuple[dict, dict[str, str]]:
    """
    Combined fetch: per-subject totals + today's recorded status.

    Replaces the pattern of calling load_attendance_totals() and then
    separately querying attendance_records for a specific date — the two
    independent DB reads (baselines + records) run in parallel, and the
    full records result is reused to derive today's per-subject status.

    Returns (totals, recorded) where:
      - totals: {subject_id: {"present": int, "conducted": int}}
      - recorded: {subject_id: status_string} for records on `today`
    """
    totals = {sid: {"present": 0, "conducted": 0} for sid in subject_ids}

    def _fetch_baselines():
        try:
            return (
                db.table("attendance_baselines")
                .select("subject_id, conducted, present")
                .eq("user_id", user_id)
                .execute()
                .data
                or []
            )
        except Exception:
            return []

    def _fetch_records():
        try:
            return (
                db.table("attendance_records")
                .select("subject_id, status, date")
                .eq("user_id", user_id)
                .execute()
                .data
                or []
            )
        except Exception:
            return []

    with ThreadPoolExecutor(max_workers=2) as pool:
        baselines_future = pool.submit(_fetch_baselines)
        records_future = pool.submit(_fetch_records)
        baselines = baselines_future.result()
        records = records_future.result()

    recorded: dict[str, str] = {}
    for b in baselines:
        sid = b.get("subject_id")
        if sid in totals:
            totals[sid]["conducted"] += int(b.get("conducted", 0) or 0)
            totals[sid]["present"] += int(b.get("present", 0) or 0)

    for r in records:
        sid = r.get("subject_id")
        if sid not in totals:
            continue
        if r.get("status") == "cancelled":
            continue
        totals[sid]["conducted"] += 1
        if r.get("status") == "present":
            totals[sid]["present"] += 1
        # Derive today's recorded status from the same records fetch.
        if r.get("date") == today and sid not in recorded:
            recorded[sid] = r.get("status", "")

    return totals, recorded


def blackout_title_for(ctx: SemesterContext, target: _date) -> str | None:
    """
    Human label for a blackout date (display only, never math).

    Matches the event starting on `target`, or an IAT range containing
    `target` (ranges are encoded as "End date: YYYY-MM-DD" in notes).
    """
    for e in ctx.events or []:
        raw = e.get("date") if isinstance(e, dict) else getattr(e, "date", None)
        day = _to_date(raw)
        if day is None:
            continue
        title = e.get("title") if isinstance(e, dict) else getattr(e, "title", "")
        title = str(title or "")
        if day == target:
            return title or "Exam / event — no classes"
        category = e.get("category", "") if isinstance(e, dict) else getattr(e, "category", "")
        notes = e.get("notes", "") if isinstance(e, dict) else getattr(e, "notes", "")
        if category == "iat" and "End date:" in str(notes):
            try:
                end = _to_date(str(notes).split("End date:")[1].strip().split()[0])
            except (ValueError, IndexError):
                continue
            if end is not None and day <= target <= end:
                return title or "IAT — no classes"
    return None
