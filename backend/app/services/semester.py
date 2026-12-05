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
from datetime import datetime as _datetime
from datetime import timezone as _timezone
from datetime import timedelta as _timedelta

from app.core import db_ops
from app.core.time import LOCAL_TZ as _LOCAL_TZ
from app.services import attendance as engine


# ── Process-wide shared thread pool ────────────────────────────
# Every request used to build its own ThreadPoolExecutor (up to five per
# forecast request). Under load that means unbounded thread/memory growth.
# A single lazily-created, bounded pool is shared by all callers instead.
# Max workers must stay >= the largest fan-out (5 parallel semester reads).
# 8 is the measured optimum on the local PostgreSQL/PostgREST harness:
# raising it to 32 reduced throughput (48→39 req/s at 50-100 concurrent) and
# increased p95 (2.2s→3.0s), so the bottleneck is downstream, not this pool.
_SHARED_MAX_WORKERS = 8

_shared_executor: ThreadPoolExecutor | None = None
_shared_executor_lock = _threading.Lock()


def get_executor() -> ThreadPoolExecutor:
    """Return the one shared, bounded executor (created on first use).

    Callers submit work and wait on their own futures; they must NEVER
    shut the pool down — it lives for the lifetime of the process.
    """
    global _shared_executor
    if _shared_executor is None:
        with _shared_executor_lock:
            if _shared_executor is None:
                _shared_executor = ThreadPoolExecutor(
                    max_workers=_SHARED_MAX_WORKERS,
                    thread_name_prefix="nobunk-db",
                )
    return _shared_executor


def reset_executor_for_tests() -> None:
    """Tear down the shared executor so tests start from a clean slate.

    Test-only helper; production code never calls this.
    """
    global _shared_executor
    with _shared_executor_lock:
        executor, _shared_executor = _shared_executor, None
    if executor is not None:
        executor.shutdown(wait=True)


# Institution timezone — single source in app.core.time (Asia/Kolkata).
# A baseline's creation DAY is the calendar day the student experienced,
# not the UTC day the row happened to land in — used only when deriving a
# legacy (NULL as_of_date) coverage bound.


def baseline_created_date(created_at) -> _date | None:
    """Local (Asia/Kolkata) calendar date of a baseline row's created_at."""
    if not created_at:
        return None
    try:
        if isinstance(created_at, _datetime):
            dt = created_at
        else:
            dt = _datetime.fromisoformat(str(created_at).replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        # Supabase TIMESTAMPTZ is stored in UTC; a naive value means UTC.
        dt = dt.replace(tzinfo=_timezone.utc)
    return dt.astimezone(_LOCAL_TZ).date()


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


def _safe_date(value):
    """Best-effort date parse — returns None instead of raising."""
    if value is None:
        return None
    try:
        return _to_date(value)
    except (ValueError, TypeError):
        return None


# ── Baseline cutoff semantics ─────────────────────────────────
#
# Invariant (one line, both sides of the product must obey it):
#
#     attendance_records count toward a subject's totals ONLY when
#         record.date > baseline.as_of_date
#
# The baseline itself covers attendance through as_of_date (INCLUSIVE).
# The cutoff is PER SUBJECT — baselines are per subject, never global.
# A subject with no baseline row is never filtered (records count as
# before). A baseline row with as_of_date IS NULL is legacy data written
# before migration 006: no cutoff is known for it, so records are counted
# as-is and the row is a candidate for the backfill (migrations/008 +
# scripts/backfill_baseline_as_of.py) — NULL is never treated as "covers
# nothing" in the write path, see _check_baseline_overlap.


def baseline_edit_window(row: dict | None) -> dict:
    """Canonical per-subject edit boundary for a baseline row.

    This is the ONE place that decides which dates History may edit. It
    mirrors the write-path rule exactly, including the legacy NULL
    fallback and the Asia/Kolkata creation-day conversion.

    Returns:
      mode: "none"          no baseline row → every date editable
            "inclusive"     as_of_date present → dates <= cutoff covered
            "before_created" legacy NULL → dates < created day covered
            "blocked"       no as_of_date and no created_at → fail closed
      cutoff: boundary date (ISO) or None
      editable_from: first editable date (ISO) or None. None means either
        "no restriction" (mode none) or "no editable dates" (mode blocked);
        callers must branch on mode.
    """
    if not row:
        return {"mode": "none", "cutoff": None, "editable_from": None}

    as_of = _safe_date(row.get("as_of_date"))
    if as_of is not None:
        return {
            "mode": "inclusive",
            "cutoff": as_of.isoformat(),
            "editable_from": (as_of + _timedelta(days=1)).isoformat(),
        }

    created = baseline_created_date(row.get("created_at"))
    if created is not None:
        return {
            "mode": "before_created",
            "cutoff": created.isoformat(),
            "editable_from": created.isoformat(),
        }

    return {"mode": "blocked", "cutoff": None, "editable_from": None}


def baseline_covers_date(row: dict | None, target_date: _date) -> bool:
    """True when `target_date` is inside this baseline's covered window."""
    window = baseline_edit_window(row)
    mode = window["mode"]
    if mode == "none":
        return False
    if mode == "blocked":
        return True
    cutoff = _safe_date(window["cutoff"])
    if cutoff is None:
        return True
    if mode == "inclusive":
        return target_date <= cutoff
    return target_date < cutoff


def baseline_cutoffs(baselines) -> dict[str, "_date | None"]:
    """subject_id → as_of_date for every baseline row (None = legacy NULL)."""
    cutoffs: dict[str, _date | None] = {}
    for b in baselines or []:
        sid = b.get("subject_id")
        if not sid:
            continue
        cutoffs[sid] = _safe_date(b.get("as_of_date"))
    return cutoffs


def count_records_after_cutoffs(records, cutoffs, subject_ids=None) -> dict[str, dict]:
    """
    Aggregate attendance records into {subject_id: {conducted, present}}.

    Rules (identical for dashboard totals and forecast totals):
      - cancelled records never count;
      - a record counts only when record.date > cutoffs.get(subject_id);
      - subjects missing from `cutoffs` have no baseline → always count;
      - an unparseable record date is counted (fail open — never lose data);
      - `subject_ids` (optional) restricts which subjects are returned.
    """
    allowed = None if subject_ids is None else set(subject_ids)
    totals: dict[str, dict] = {}
    if allowed is not None:
        totals = {sid: {"conducted": 0, "present": 0} for sid in allowed}

    for r in records or []:
        sid = r.get("subject_id")
        if not sid or (allowed is not None and sid not in allowed):
            continue
        if r.get("status") == "cancelled":
            continue
        cutoff = (cutoffs or {}).get(sid)
        if cutoff is not None:
            rec_date = _safe_date(r.get("date"))
            if rec_date is not None and rec_date <= cutoff:
                continue  # already covered by the baseline
        bucket = totals.setdefault(sid, {"conducted": 0, "present": 0})
        # One UI row can represent several same-day sessions of a subject
        # (e.g. Friday Java x2). The record stores how many it covers so the
        # totals agree with the schedule engine instead of undercounting.
        weight = max(1, int(r.get("session_count") or 1))
        bucket["conducted"] += weight
        if r.get("status") == "present":
            bucket["present"] += weight
    return totals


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

    def last_completed_session(self, section: str, batch: str | None, before: _date) -> _date | None:
        """
        Last date STRICTLY BEFORE `before` holding ≥1 attendance-bearing
        session for this section/batch. None when nothing has been held yet.

        This is "the last class day that has already finished" — the cutoff
        a baseline created on `before` should cover.
        """
        before = _to_date(before)
        if before is None:
            return None
        end = before - _timedelta(days=1)
        if end < self.start_date:
            return None
        latest = None
        for sess in self.sessions_between(self.start_date, end, section, batch):
            d = _safe_date(sess.get("date"))
            if d is not None and (latest is None or d > latest):
                latest = d
        return latest


def baseline_as_of_date(ctx: SemesterContext, section: str, batch: str | None, today: _date) -> _date:
    """
    Coverage cutoff (attendance_baselines.as_of_date) for a baseline created
    on `today`.

    ASSUMPTION (documented product rule): a baseline created during
    onboarding represents attendance already COMPLETED before tracking
    begins, so it covers through the last class day strictly BEFORE today.
    Sessions held today are still the student's to mark individually —
    covering them in the baseline would count them twice once they are
    recorded in-app.

    When no session has been held yet (onboarding on/before the semester
    start), returns the day before semester start: a cutoff that covers
    nothing, which is exactly what the baseline can claim.
    """
    last = ctx.last_completed_session(section, batch, today)
    if last is not None:
        return last
    return ctx.start_date - _timedelta(days=1)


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
    sem_result = db_ops.read(
        "load semester config",
        lambda: (
            db.table("semester_config")
            .select("start_date, end_date")
            .eq("id", semester_id)
            .execute()
        ),
    )
    if not sem_result.data:
        raise ValueError("Semester not found")
    sem = sem_result.data[0]

    # ── 5 independent reads in parallel ─────────────────────
    # These tables are the schedule's source of truth. A failed read must
    # fail the request, never silently degrade to "no entries/events": an
    # empty events list would turn IAT/exam blackouts into ordinary class
    # days and hand students phantom bunk budgets.
    def _read(table: str, columns: str) -> list:
        result = db_ops.read(
            f"load {table}",
            lambda: (
                db.table(table)
                .select(columns)
                .eq("semester_id", semester_id)
                .execute()
            ),
        )
        return result.data or []

    def _fetch_entries():
        return _read("timetable_entries", "*")

    def _fetch_holidays():
        return [
            {"date": _to_date(h.get("date"))}
            for h in _read("holidays", "date")
            if h.get("date") is not None
        ]

    def _fetch_overrides():
        data = _read(
            "timetable_overrides",
            "id, override_date, override_type, target_day_of_week, subject_id, created_at",
        )
        for o in data:
            if isinstance(o.get("override_date"), str):
                o["override_date"] = _to_date(o["override_date"])
        # Deterministic conflict resolution: the DB trigger resolves multiple
        # replace_day rows by (created_at, id); the engine must use the same
        # order instead of relying on PostgREST's physical row order.
        data.sort(key=lambda o: (str(o.get("created_at") or ""), str(o.get("id") or "")))
        return data

    def _fetch_events():
        return _read("events", "title, date, category, notes")

    def _fetch_subjects():
        return _read("subjects", "id, name, is_lab")

    results = {}
    pool = get_executor()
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


def _fetch_attendance_inputs(db, user_id: str) -> tuple[list, list]:
    """Read baselines + records in parallel; raise on any failure.

    A failed read must never look like "no baselines / no records": that
    would silently inflate attendance (missing absences) or drop baseline
    coverage, and the engine would then emit unsafe bunk advice.
    """
    def _fetch_baselines():
        result = db_ops.read(
            "load attendance baselines",
            lambda: (
                db.table("attendance_baselines")
                .select("subject_id, conducted, present, as_of_date")
                .eq("user_id", user_id)
                .execute()
            ),
        )
        return result.data or []

    def _fetch_records():
        result = db_ops.read(
            "load attendance records",
            lambda: (
                db.table("attendance_records")
                .select("subject_id, status, date, session_count")
                .eq("user_id", user_id)
                .execute()
            ),
        )
        return result.data or []

    pool = get_executor()
    baselines_future = pool.submit(_fetch_baselines)
    records_future = pool.submit(_fetch_records)
    # Resolve both futures even if the first raises, so a failed read cannot
    # leave an unobserved exception in the shared pool.
    baselines_error = records_error = None
    try:
        baselines = baselines_future.result()
    except Exception as exc:  # noqa: BLE001 - re-raised after joining
        baselines, baselines_error = [], exc
    try:
        records = records_future.result()
    except Exception as exc:  # noqa: BLE001 - re-raised after joining
        records, records_error = [], exc
    if baselines_error is not None:
        raise baselines_error
    if records_error is not None:
        raise records_error
    return baselines, records


def load_attendance_totals(db, user_id: str, subject_ids: list) -> dict:
    """
    Per-subject (present, conducted) totals = baselines + records.

    Cancelled records are excluded. Returns {subject_id: {"present": int,
    "conducted": int}}. Same composition rule as the dashboard: records only
    count after their subject's baseline cutoff (record.date > as_of_date).

    The two DB reads (baselines + records) run in parallel. Any read failure
    raises a typed dependency error; it is never converted to empty data.
    """
    baselines, records = _fetch_attendance_inputs(db, user_id)
    return compose_totals(subject_ids, baselines, records)


def compose_totals(subject_ids: list, baselines: list, records: list) -> dict:
    """
    baselines + records → {subject_id: {"present", "conducted"}}.

    The single composition rule shared by the dashboard and both forecast
    totals: every baseline adds its own (conducted, present); a record counts
    only when record.date > that subject's baseline as_of_date.
    """
    totals = {sid: {"present": 0, "conducted": 0} for sid in subject_ids}

    for b in baselines or []:
        sid = b.get("subject_id")
        if sid in totals:
            totals[sid]["conducted"] += int(b.get("conducted", 0) or 0)
            totals[sid]["present"] += int(b.get("present", 0) or 0)

    cutoffs = baseline_cutoffs(baselines)
    for sid, bucket in count_records_after_cutoffs(records, cutoffs, subject_ids).items():
        totals[sid]["conducted"] += bucket["conducted"]
        totals[sid]["present"] += bucket["present"]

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

    Totals use exactly the same baseline-cutoff composition as
    load_attendance_totals() and the dashboard.

    Returns (totals, recorded) where:
      - totals: {subject_id: {"present": int, "conducted": int}}
      - recorded: {subject_id: status_string} for records on `today`

    Any read failure raises a typed dependency error; it is never converted
    to empty data.
    """
    baselines, records = _fetch_attendance_inputs(db, user_id)
    totals = compose_totals(subject_ids, baselines, records)

    recorded: dict[str, str] = {}
    for r in records or []:
        sid = r.get("subject_id")
        if not sid or sid not in totals or sid in recorded:
            continue
        if r.get("status") == "cancelled":
            continue  # a cancelled class shows as "not recorded", not a status
        # Today's mark is a UI signal, not a total: show whatever was
        # recorded today regardless of the baseline cutoff (today is always
        # after the cutoff for baselines created through onboarding).
        if r.get("date") == today:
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
        # Only events that actually suppress classes may explain a blackout.
        # A parents_meet/general row sharing an IAT date must not steal the
        # label (and a non-blackout event alone is never a blackout).
        category = str(e.get("category", "") if isinstance(e, dict) else getattr(e, "category", ""))
        if category not in engine.BLACKOUT_CATEGORIES:
            continue
        title = e.get("title") if isinstance(e, dict) else getattr(e, "title", "")
        title = str(title or "")
        if day == target:
            return title or "Exam / event — no classes"
        notes = e.get("notes", "") if isinstance(e, dict) else getattr(e, "notes", "")
        if category == "iat" and "End date:" in str(notes):
            try:
                end = _to_date(str(notes).split("End date:")[1].strip().split()[0])
            except (ValueError, IndexError):
                continue
            if end is not None and day <= target <= end:
                return title or "IAT — no classes"
    return None
