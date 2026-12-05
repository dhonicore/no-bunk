import logging
import threading
from datetime import date as _date
from types import SimpleNamespace
from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core import db_ops
from app.core.database import get_user_db
from app.core.errors import DependencyIncompatible
from app.core.auth import get_current_user_id, get_auth_claims
from app.routes.users import ensure_user_exists
from app.models.attendance import (
    AttendanceRecordCreate,
    AttendanceRecordBulk,
    AttendanceBaselineCreate,
    AttendanceBaselineBulk,
)
from app.services.attendance import is_holiday, effective_day_of_week, resolve_today_schedule
from app.services.semester import (
    SemesterContext,
    baseline_as_of_date,
    baseline_edit_window,
    load_semester_context,
    _safe_date,
)
from app.core.time import today_local

router = APIRouter(prefix="/api/attendance", tags=["attendance"])
logger = logging.getLogger(__name__)


# ─── Helpers ──────────────────────────────────────────────────


def _validate_user(db, user_id: str, claims: dict | None = None) -> dict:
    """Fetch and return user, provisioning first-time users instead of 404."""
    return ensure_user_exists(db, user_id, claims or {})


def _is_unique_violation(error: Exception) -> bool:
    """Postgres 23505 — the unique key on this INSERT is (user, subject, date, session_index)."""
    return getattr(error, "code", None) == "23505" or "23505" in str(error)


# ─── Schema compatibility: migration 013 is not always applied ─────────
#
# The aggregate write path (session_index = 0) does not need the slot
# column: pre-013 databases already have the (user, subject, date) unique
# key and the session_count column from 010. Production can therefore keep
# marking attendance while 013 is pending. Per-slot writes (session_index
# > 0) genuinely need the new column and fail closed with 503 instead of
# silently collapsing two sessions into one row.
#
# The capability is detected once per process. A missing column is a
# deployment signal, not a user error: log it clearly and keep the
# aggregate path working. Apply migrations/013_record_session_index.sql to
# enable per-slot records.
_session_index_capability: bool | None = None
_session_index_lock = threading.Lock()


def reset_session_index_capability() -> None:
    """Test/deploy helper: forget the cached schema capability."""
    global _session_index_capability
    with _session_index_lock:
        _session_index_capability = None


def _is_missing_session_index_error(error: Exception) -> bool:
    """True for PostgREST 42703 specifically about attendance_records.session_index."""
    code = getattr(error, "code", None)
    text = f"{getattr(error, 'message', '')} {error}".lower()
    return code == "42703" and "session_index" in text


def _session_index_supported() -> bool:
    """Whether the slot column is known to exist.

    ``None`` means "not learned yet": the next real query tries the slot
    column first and falls back on 42703. This avoids a separate probe
    query on every cold process and lets the actual operation teach us the
    schema.
    """
    return _session_index_capability is not False


def _mark_session_index_unavailable() -> None:
    global _session_index_capability
    with _session_index_lock:
        if _session_index_capability is not False:
            _session_index_capability = False
            logger.warning(
                "attendance_records.session_index is missing; using the legacy "
                "aggregate key. Apply migrations/013_record_session_index.sql to "
                "enable per-slot attendance."
            )


def _legacy_record_columns() -> str:
    return "id, user_id, subject_id, date, status, session_count, created_at"


def _find_existing_record(
    db, user_id: str, subject_id: str, target_date: _date, session_index: int
) -> list[dict]:
    """Read the row for this key, tolerating a pre-013 schema.

    On a pre-013 database there is only one row per (user, subject, date),
    so the aggregate lookup is exact. On a post-013 database the slot
    discriminator is part of the key.
    """
    if _session_index_supported():
        try:
            result = db_ops.read(
                "find attendance record",
                lambda: (
                    db.table("attendance_records")
                    .select("id, user_id, subject_id, date, session_index, status, session_count, created_at")
                    .eq("user_id", user_id)
                    .eq("subject_id", subject_id)
                    .eq("date", target_date.isoformat())
                    .eq("session_index", session_index)
                    .execute()
                ),
            )
            return result.data or []
        except DependencyIncompatible as exc:
            if not _is_missing_session_index_error(exc.cause or exc):
                raise
            _mark_session_index_unavailable()

    result = db_ops.read(
        "find legacy attendance record",
        lambda: (
            db.table("attendance_records")
            .select(_legacy_record_columns())
            .eq("user_id", user_id)
            .eq("subject_id", subject_id)
            .eq("date", target_date.isoformat())
            .execute()
        ),
    )
    return result.data or []


def _insert_record(db, row: dict, session_index: int):
    """Insert one record, omitting session_index on a pre-013 database."""
    if _session_index_supported():
        try:
            return (
                db.table("attendance_records")
                .insert({**row, "session_index": session_index})
                .execute()
            )
        except Exception as exc:
            if not _is_missing_session_index_error(exc):
                raise
            _mark_session_index_unavailable()
    return db.table("attendance_records").insert(row).execute()


def _delete_record_row(
    db, user_id: str, subject_id: str, target_date: _date, session_index: int
):
    """Delete one record, tolerating a pre-013 schema for the aggregate row."""
    if session_index > 0 and not _session_index_supported():
        raise HTTPException(
            status_code=503,
            detail="Per-session attendance is unavailable until the database migration is applied.",
        )
    if _session_index_supported():
        try:
            return (
                db.table("attendance_records")
                .delete()
                .eq("user_id", user_id)
                .eq("subject_id", subject_id)
                .eq("date", target_date.isoformat())
                .eq("session_index", session_index)
                .execute()
            )
        except Exception as exc:
            if not _is_missing_session_index_error(exc):
                raise
            _mark_session_index_unavailable()
            if session_index > 0:
                raise HTTPException(
                    status_code=503,
                    detail="Per-session attendance is unavailable until the database migration is applied.",
                )
    return (
        db.table("attendance_records")
        .delete()
        .eq("user_id", user_id)
        .eq("subject_id", subject_id)
        .eq("date", target_date.isoformat())
        .execute()
    )


def _parse_iso_date(value) -> _date | None:
    """Parse an ISO date value (YYYY-MM-DD) → date, or None if unusable.

    Canonicalised on ``semester._safe_date`` (single fromisoformat path);
    truncates to the date part first so TIMESTAMPTZ strings still parse.
    """
    if not value:
        return None
    return _safe_date(str(value)[:10])


def _count_scheduled_classes(
    db, semester_id: str, section: str, batch: str | None, through: _date | None = None
) -> dict[str, int]:
    """
    Count scheduled classes per subject from semester start through `through`
    (default: today).

    Delegates to the single semester schedule engine (blackouts,
    holidays, overrides, lab-batch resolution included) — the same
    source that produces remaining_classes. Kept as the one-line bridge
    for callers that do not already hold a SemesterContext.
    """
    if through is None:
        through = today_local()
    # The caller already loaded this context; a failure here is a dependency
    # failure, never "zero scheduled classes" (which would silently reject or
    # accept a baseline against incomplete data).
    ctx = load_semester_context(db, semester_id)
    if through < ctx.start_date:
        return {}
    return ctx.past_counts(section, batch, through)


def _validate_subject_from_ctx(ctx: SemesterContext, subject_id: str) -> dict:
    """Validate subject exists in the cached semester context, or raise 404."""
    if subject_id in ctx.subject_map:
        return {"id": subject_id, "name": ctx.subject_map[subject_id]}
    raise HTTPException(status_code=404, detail="Subject not found or does not belong to this semester")


def _validate_scheduled_from_ctx(
    ctx: SemesterContext,
    section: str,
    batch: str | None,
    subject_id: str,
    target_date: _date,
):
    """
    Validate that a real attendance-bearing session exists for this subject
    on this date, for the user's section/batch.

    The decision is delegated to the SAME engine that generates every other
    count in the product (resolve_today_schedule), so blackout dates,
    cancel_subject overrides, holidays, off days, replace_day overrides and
    lab-batch resolution can never disagree with the forecast: a session the
    engine says does not exist cannot be recorded here.
    """
    # A record is a log of a class that already happened. Future dates and
    # dates outside the semester have no business in attendance_records —
    # they would inflate the totals while remaining_classes still counts the
    # same session (double counting).
    if target_date > today_local():
        raise HTTPException(status_code=400, detail="Cannot record attendance for a future date")
    if target_date < ctx.start_date or target_date > ctx.end_date:
        raise HTTPException(status_code=400, detail="Date is outside the semester")

    if is_holiday(target_date, ctx.holidays):
        raise HTTPException(status_code=400, detail="Cannot record attendance on a holiday")

    effective_dow = effective_day_of_week(target_date, target_date.weekday(), ctx.overrides)
    if effective_dow is None:
        raise HTTPException(status_code=400, detail="No classes scheduled for this date (day off)")

    classes = resolve_today_schedule(
        target_date=target_date,
        base_day_of_week=target_date.weekday(),
        entries=ctx.entries,
        holidays=ctx.holidays,
        overrides=ctx.overrides,
        section=section,
        batch=batch,
        subject_map=ctx.subject_map,
        blackout_dates=ctx.blackout_dates,
    )
    sessions = [c for c in classes if c.get("subject_id") == subject_id]
    if not sessions:
        raise HTTPException(
            status_code=400,
            detail=f"Subject is not scheduled for your section/batch on {target_date.isoformat()}",
        )
    # A subject can have TWO sessions on one day (Friday Java). The UI groups
    # them into one markable row, so that single row must contribute both
    # sessions to conducted/present — otherwise totals undercount (47 vs 48).
    return len(sessions)


def _check_baseline_overlap(db, user_id: str, subject_id: str, target_date: _date) -> None:
    """
    Reject attendance for a date already covered by this subject's baseline.

    Covered means target_date <= baseline.as_of_date (the baseline covers
    through as_of_date, INCLUSIVE — the record/baseline sides of the
    invariant are exact complements). Recording there would count the same
    class twice.

    Legacy rows (as_of_date IS NULL, written before migration 006) are NOT
    treated as "covers nothing" — that would silently let potentially
    duplicated records through. They are ambiguous data pending backfill
    (migrations/008 + scripts/backfill_baseline_as_of.py), so the safest
    signal actually available is used: a baseline row created at T cannot
    cover anything from its creation day onward, so only dates strictly
    BEFORE the creation day are blocked. That blocks backdated inserts into
    the covered window while never blocking day-to-day recording (creation
    day is in the past for every legacy row). Rows missing both timestamps
    fail closed until backfilled.

    A failure of the lookup itself fails CLOSED (503): allowing an insert
    when coverage cannot be determined would silently double-count
    attendance. Transient DB errors are logged, not echoed to the client.
    """
    try:
        baseline = (
            db.table("attendance_baselines")
            .select("as_of_date, created_at")
            .eq("user_id", user_id)
            .eq("subject_id", subject_id)
            .execute()
        )
        if not baseline.data:
            return

        row = baseline.data[0]
        window = baseline_edit_window(row)
        mode = window["mode"]
        if mode == "none":
            return
        if mode == "inclusive":
            cutoff = _parse_iso_date(window["cutoff"])
            if cutoff is not None and target_date <= cutoff:
                raise HTTPException(
                    status_code=400,
                    detail=f"Attendance for {target_date.isoformat()} is already covered by your onboarding baseline (up to {cutoff.isoformat()}). Per-class edits start after that date.",
                )
            return
        if mode == "before_created":
            cutoff = _parse_iso_date(window["cutoff"])
            if cutoff is not None and target_date < cutoff:
                raise HTTPException(
                    status_code=400,
                    detail=f"Attendance for {target_date.isoformat()} predates this subject's baseline "
                           f"(created {cutoff.isoformat()}, coverage date missing). Recording it here "
                           "could double-count against the baseline.",
                )
            return
        # blocked: no as_of_date and no usable created_at.
        raise HTTPException(
            status_code=400,
            detail="This subject's baseline has no coverage date (legacy data). "
                   "It must be backfilled before attendance can be recorded for it.",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.warning("Baseline overlap check unavailable for user=%s subject=%s: %s: %s",
                       user_id, subject_id, type(e).__name__, e)
        raise HTTPException(
            status_code=503,
            detail="Attendance validation is temporarily unavailable. Please retry.",
        )


def _check_baseline_overlap_batched(
    db, user_id: str, keys: list[tuple[str, _date]]
) -> None:
    """Batched version of _check_baseline_overlap: 1 query for N subjects.

    Same fail-closed semantics and identical error messages as the
    single-subject version — only the fetch is batched via
    ``in_("subject_id", ids)``. Raises the first violation encountered
    (sorted by subject_id for determinism).
    """
    if not keys:
        return
    subject_ids = sorted({sid for sid, _ in keys})
    try:
        rows = (
            db.table("attendance_baselines")
            .select("subject_id, as_of_date, created_at")
            .eq("user_id", user_id)
            .in_("subject_id", subject_ids)
            .execute()
        ).data or []
    except Exception as e:
        logger.warning("Batched baseline overlap check unavailable for user=%s: %s: %s",
                       user_id, type(e).__name__, e)
        raise HTTPException(
            status_code=503,
            detail="Attendance validation is temporarily unavailable. Please retry.",
        )
    by_subject = {r.get("subject_id"): r for r in rows if r.get("subject_id")}
    for subject_id, target_date in sorted(keys):
        row = by_subject.get(subject_id)
        if not row:
            continue
        window = baseline_edit_window(row)
        mode = window["mode"]
        if mode == "none":
            continue
        if mode == "inclusive":
            cutoff = _parse_iso_date(window["cutoff"])
            if cutoff is not None and target_date <= cutoff:
                raise HTTPException(
                    status_code=400,
                    detail=f"Attendance for {target_date.isoformat()} is already covered by your onboarding baseline (up to {cutoff.isoformat()}). Per-class edits start after that date.",
                )
            continue
        if mode == "before_created":
            cutoff = _parse_iso_date(window["cutoff"])
            if cutoff is not None and target_date < cutoff:
                raise HTTPException(
                    status_code=400,
                    detail=f"Attendance for {target_date.isoformat()} predates this subject's baseline "
                           f"(created {cutoff.isoformat()}, coverage date missing). Recording it here "
                           "could double-count against the baseline.",
                )
            continue
        raise HTTPException(
            status_code=400,
            detail="This subject's baseline has no coverage date (legacy data). "
                   "It must be backfilled before attendance can be recorded for it.",
        )


# ─── Baselines ───────────────────────────────────────────────


@router.post("/baseline")
def set_baseline(
    payload: AttendanceBaselineBulk,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    user = _validate_user(db, user_id, get_auth_claims(request))

    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    # Coverage cutoff: attendance ALREADY COMPLETED before tracking begins,
    # i.e. the last class day strictly before today (holidays, overrides,
    # blackouts and lab batches all apply — it comes from the same schedule
    # engine as every other count). Today's sessions are left for the student
    # to mark individually; covering them here would double-count them.
    #
    # ASSUMPTION: onboarding reports scheduled counts through this same cutoff
    # (/api/onboarding/scheduled-counts), so `conducted` the client sends is
    # exactly the coverage the baseline claims. Example: onboarding on
    # 2026-09-14 (a holiday, after a week starting 2026-09-08) →
    # as_of_date = 2026-09-12, the last day classes were actually held.
    as_of_date = baseline_as_of_date(ctx, section, batch, today_local())

    # `conducted` may only cover classes held through the cutoff, using the
    # cohort stored on the authenticated user's row (never client input).
    scheduled = _count_scheduled_classes(db, semester_id, section, batch, as_of_date)
    subject_names = ctx.subject_map

    # Reject empty/duplicate payloads before touching the database. An empty
    # save must not mark the account onboarded without a baseline.
    if not payload.baselines:
        raise HTTPException(status_code=400, detail="At least one baseline is required")
    subject_ids = [b.subject_id for b in payload.baselines]
    if len(set(subject_ids)) != len(subject_ids):
        raise HTTPException(status_code=400, detail="Duplicate subject in baseline payload")

    # One records read for all subjects (was one query per subject).
    records_by_subject: dict[str, list] = {}
    records = db_ops.read(
        "load baseline overlap records",
        lambda: (
            db.table("attendance_records")
            .select("subject_id, date")
            .eq("user_id", user_id)
            .in_("subject_id", subject_ids)
            .execute()
        ),
    ).data or []
    for r in records:
        sid = r.get("subject_id")
        if sid:
            records_by_subject.setdefault(sid, []).append(r)

    for b in payload.baselines:
        _validate_subject_from_ctx(ctx, b.subject_id)
        max_scheduled = scheduled.get(b.subject_id, 0)
        if b.conducted > max_scheduled:
            name = subject_names.get(b.subject_id, b.subject_id)
            raise HTTPException(
                status_code=400,
                detail=f"conducted ({b.conducted}) exceeds scheduled ({max_scheduled}) for {name}",
            )

        # A baseline covers attendance through as_of_date INCLUSIVELY.
        # Re-submitting with a later cutoff would silently exclude any
        # records already logged in between (count_records_after_cutoffs
        # drops record.date <= cutoff). Refuse instead of losing them.
        covered = [
            r for r in records_by_subject.get(b.subject_id, [])
            if (d := _parse_iso_date(r.get("date"))) is not None and d <= as_of_date
        ]
        if covered:
            name = subject_names.get(b.subject_id, b.subject_id)
            raise HTTPException(
                status_code=400,
                detail=(
                    f"{name} has {len(covered)} attendance record(s) on or before "
                    f"{as_of_date.isoformat()}. Delete or adjust them before moving "
                    "the baseline cutoff forward — they would otherwise stop counting."
                ),
            )

    # One idempotent upsert for the whole payload (was one SELECT plus one
    # UPDATE per existing subject). The unique key is (user_id, subject_id).
    rows = [
        {
            "user_id": user_id,
            "subject_id": b.subject_id,
            "conducted": b.conducted,
            "present": b.present,
            "as_of_date": as_of_date.isoformat(),
        }
        for b in payload.baselines
    ]
    db_ops.write(
        "upsert attendance baselines",
        lambda: (
            db.table("attendance_baselines")
            .upsert(rows, on_conflict="user_id,subject_id")
            .execute()
        ),
    )

    # Only a successful baseline save marks the account onboarded. Clients
    # cannot flip this flag through PATCH /api/users/me. A failure here is
    # returned to the client (the retry is safe: baselines are upserts).
    db_ops.write(
        "mark user onboarded",
        lambda: db.table("users").update({"onboarded": True}).eq("id", user_id).execute(),
    )

    return {"message": "baselines set", "count": len(payload.baselines)}


@router.get("/baseline")
def get_baselines(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    # No embedded `subjects(...)` join: same PostgREST schema-cache risk as
    # the old timetable/semester endpoint. Merge names in Python instead.
    result = db_ops.read(
        "load attendance baselines",
        lambda: (
            db.table("attendance_baselines")
            .select("id, user_id, subject_id, conducted, present, as_of_date, "
                    "created_at, updated_at")
            .eq("user_id", user_id)
            .execute()
        ),
    )
    baselines = result.data or []
    subject_ids = [b.get("subject_id") for b in baselines if b.get("subject_id")]
    subject_map: dict = {}
    if subject_ids:
        # Names are display data, but a failed read must not silently return
        # baselines with missing subject names: History uses this payload to
        # gate edits, and a partial payload is indistinguishable from a
        # subject that no longer exists.
        subjects_result = db_ops.read(
            "load baseline subjects",
            lambda: (
                db.table("subjects")
                .select("id, name, is_lab")
                .in_("id", subject_ids)
                .execute()
            ),
        )
        subject_map = {s.get("id"): s for s in (subjects_result.data or [])}
    for b in baselines:
        subj = subject_map.get(b.get("subject_id"), {})
        b["subjects"] = {"name": subj.get("name"), "is_lab": subj.get("is_lab", False)}
        # Canonical edit boundary: the frontend must not re-derive the
        # legacy NULL / created_at / timezone rules in React.
        window = baseline_edit_window(b)
        b["edit_mode"] = window["mode"]
        b["edit_cutoff"] = window["cutoff"]
        b["editable_from"] = window["editable_from"]
    return {"baselines": baselines}


# ─── Records ─────────────────────────────────────────────────


@router.post("/record")
def mark_record(
    record: AttendanceRecordCreate,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    """
    Mark a single attendance record. Upserts by
    (user_id, subject_id, date, session_index).

    session_index = 0 is the day aggregate (current UI behavior, covers all
    of the day's sessions for the subject). session_index >= 1 addresses a
    single slot on a multi-session day (e.g. Friday Java x2). Clients must
    use EITHER the aggregate OR slot rows for a given day, not both —
    totals sum session_count across rows.

    Validates:
    - User exists
    - Subject exists in user's semester
    - Date has a scheduled class for user's section/batch
    - Date is not a holiday or off day
    - Status is present or absent
    """
    # 1. Validate user
    user = _validate_user(db, user_id, get_auth_claims(request))
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    # 2. Load semester context (cached after first call)
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    # 3. Validate subject + schedule using cached context (0 DB queries)
    _validate_subject_from_ctx(ctx, record.subject_id)
    aggregate_count = _validate_scheduled_from_ctx(
        ctx, section, batch, record.subject_id, record.date
    )
    # Slot rows cover exactly one session; the aggregate covers the day.
    session_count = 1 if record.session_index > 0 else aggregate_count

    # Per-slot rows need migration 013. The aggregate path (the only one
    # the current UI uses) works on both schemas.
    if record.session_index > 0 and not _session_index_supported():
        raise HTTPException(
            status_code=503,
            detail="Per-session attendance is unavailable until the database migration is applied.",
        )

    # 4. Check if record already exists (upsert by user + subject + date + slot)
    existing_rows = _find_existing_record(
        db, user_id, record.subject_id, record.date, record.session_index
    )
    if record.session_index > 0 and not _session_index_supported():
        raise HTTPException(
            status_code=503,
            detail="Per-session attendance is unavailable until the database migration is applied.",
        )

    # 5. Baseline overlap check — only for NEW records (INSERT).
    # Updating an existing record does not change conducted count,
    # so it cannot double-count against the baseline.
    if not existing_rows:
        _check_baseline_overlap(db, user_id, record.subject_id, record.date)

    # 6. Upsert record
    if existing_rows:
        result = db_ops.write(
            "update attendance record",
            lambda: (
                db.table("attendance_records")
                .update({"status": record.status.value, "session_count": session_count})
                .eq("id", existing_rows[0]["id"])
                .execute()
            ),
        )
    else:
        row = {
            "user_id": user_id,
            "subject_id": record.subject_id,
            "date": record.date.isoformat(),
            "status": record.status.value,
            "session_count": session_count,
        }
        try:
            result = db_ops.write(
                "insert attendance record",
                lambda: _insert_record(db, row, record.session_index),
            )
        except Exception as exc:
            if not _is_unique_violation(exc):
                raise
            # Two concurrent marks for the same key: the loser must not
            # become a 500. Re-read the winning row and return it — an upsert
            # from the caller's point of view.
            winning_rows = _find_existing_record(
                db, user_id, record.subject_id, record.date, record.session_index
            )
            if not winning_rows:
                logger.warning(
                    "attendance insert race for user=%s subject=%s date=%s: "
                    "winning row not visible on re-read",
                    user_id, record.subject_id, record.date.isoformat(),
                )
                raise HTTPException(
                    status_code=409,
                    detail="This attendance record was changed by another request. Please retry.",
                )
            result = SimpleNamespace(data=winning_rows)

    data = result.data[0] if result.data else {}
    # Keep the response shape stable for clients/tests on a pre-013 schema.
    data.setdefault("session_index", record.session_index)
    return {"message": "record marked", "data": data}


@router.post("/record/bulk")
def mark_records_bulk(
    payload: AttendanceRecordBulk,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    """Mark multiple attendance records at once. Each record is validated individually."""
    user = _validate_user(db, user_id, get_auth_claims(request))
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    # Load semester context once (cached after first call)
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    # Validate all subjects + schedules using cached context (0 DB queries per record)
    # Slot rows cover one session; the day aggregate covers the whole day.
    session_counts: dict[tuple[str, str, int], int] = {}
    for r in payload.records:
        _validate_subject_from_ctx(ctx, r.subject_id)
        aggregate = _validate_scheduled_from_ctx(
            ctx, section, batch, r.subject_id, r.date
        )
        session_counts[(r.subject_id, r.date.isoformat(), r.session_index)] = (
            1 if r.session_index > 0 else aggregate
        )

    # Per-slot rows need migration 013; aggregate-only batches work on both.
    has_slots = any(r.session_index > 0 for r in payload.records)
    supports_slots = _session_index_supported()
    if has_slots and not supports_slots:
        raise HTTPException(
            status_code=503,
            detail="Per-session attendance is unavailable until the database migration is applied.",
        )

    # Batch-fetch existing records for this user in one query instead of N queries
    dates = [r.date.isoformat() for r in payload.records]
    existing_records = None
    if supports_slots:
        try:
            existing_records = db_ops.read(
                "load existing attendance records",
                lambda: (
                    db.table("attendance_records")
                    .select("id, subject_id, date, session_index")
                    .eq("user_id", user_id)
                    .in_("date", dates)
                    .execute()
                ),
            ).data or []
        except DependencyIncompatible as exc:
            if not _is_missing_session_index_error(exc.cause or exc):
                raise
            _mark_session_index_unavailable()
            supports_slots = False
            if has_slots:
                raise HTTPException(
                    status_code=503,
                    detail="Per-session attendance is unavailable until the database migration is applied.",
                )
    if existing_records is None:
        existing_records = db_ops.read(
            "load legacy attendance records",
            lambda: (
                db.table("attendance_records")
                .select("id, subject_id, date")
                .eq("user_id", user_id)
                .in_("date", dates)
                .execute()
            ),
        ).data or []
        for rec in existing_records:
            rec["session_index"] = 0

    existing_map = {
        (rec["subject_id"], rec["date"], int(rec.get("session_index", 0) or 0)): rec["id"]
        for rec in existing_records
    }

    # Only NEW records can double-count against a baseline. Updates to an
    # existing row (and later duplicates of the same key inside this batch)
    # leave the conducted count unchanged — the single-record endpoint has
    # followed this rule since b63fc6f; bulk must agree.
    # Batched: one baselines query for all new subjects, not one per record.
    # Overlap is per (subject, date); slots on the same day check once.
    checked_slots: set[tuple[str, str, int]] = set()
    checked_days: set[tuple[str, str]] = set()
    new_keys: list[tuple[str, _date]] = []
    for r in payload.records:
        slot_key = (r.subject_id, r.date.isoformat(), r.session_index)
        if slot_key in existing_map or slot_key in checked_slots:
            continue
        checked_slots.add(slot_key)
        day_key = (r.subject_id, r.date.isoformat())
        if day_key in checked_days:
            continue
        checked_days.add(day_key)
        new_keys.append((r.subject_id, r.date))
    _check_baseline_overlap_batched(db, user_id, new_keys)

    # One idempotent upsert for the whole batch. The natural key makes a
    # retried request (or a concurrent duplicate) update the same row instead
    # of inserting a second one. This also removes the previous per-row
    # UPDATE loop (N+1) and makes partial batch failures atomic at the
    # statement level.
    rows_by_key: dict[tuple[str, str, int], dict] = {}
    created = 0
    updated = 0
    for r in payload.records:
        key = (r.subject_id, r.date.isoformat(), r.session_index)
        if key in rows_by_key:
            rows_by_key[key].update(
                status=r.status.value,
                session_count=session_counts[key],
            )
            updated += 1
            continue
        row = {
            "user_id": user_id,
            "subject_id": r.subject_id,
            "date": r.date.isoformat(),
            "status": r.status.value,
            "session_count": session_counts[key],
        }
        if supports_slots:
            row["session_index"] = r.session_index
        rows_by_key[key] = row
        if key in existing_map:
            updated += 1
        else:
            created += 1

    rows = list(rows_by_key.values())
    if rows:
        on_conflict = (
            "user_id,subject_id,date,session_index"
            if supports_slots
            else "user_id,subject_id,date"
        )
        db_ops.write(
            "upsert attendance records",
            lambda: (
                db.table("attendance_records")
                .upsert(rows, on_conflict=on_conflict)
                .execute()
            ),
        )

    return {"message": "records marked", "created": created, "updated": updated}


@router.delete("/record")
def delete_record(
    subject_id: str,
    date: str,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    session_index: int = 0,
):
    """
    Delete one attendance record (undo a mark), returning to Unmarked.

    Idempotent: deleting a non-existent record succeeds with deleted=false,
    so retries are safe. Scoped to the authenticated user by both the
    query filter and RLS (records_delete_own) — a user can never delete
    another user's attendance.

    Validation is deliberately lighter than the record (POST) endpoint:
    user enrollment + subject membership only. Schedule state is NOT
    checked — undo must keep working after timetable edits, and removing
    a row can never corrupt calculations (it restores the unmarked state).
    """
    # 1. Validate user
    user = _validate_user(db, user_id, get_auth_claims(request))
    semester_id = user.get("semester_id")

    if not semester_id:
        raise HTTPException(status_code=400, detail="User is not enrolled in a semester")

    # 2. Load semester context (cached after first call)
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    # 3. Validate subject belongs to this semester (0 DB queries)
    _validate_subject_from_ctx(ctx, subject_id)

    # 4. Validate date format
    try:
        target_date = _date.fromisoformat(date)
    except ValueError:
        raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")

    # 5. Delete scoped to the authenticated user (one slot; default 0 = aggregate)
    result = db_ops.write(
        "delete attendance record",
        lambda: _delete_record_row(db, user_id, subject_id, target_date, session_index),
    )

    deleted_rows = result.data or []
    return {
        "message": "record deleted" if deleted_rows else "no record found",
        "deleted": bool(deleted_rows),
    }


@router.get("/records")
def get_records(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    subject_id: str | None = None,
):
    supports_slots = _session_index_supported()
    records = None
    if supports_slots:
        try:
            def _query():
                query = (
                    db.table("attendance_records")
                    .select("id, user_id, subject_id, date, session_index, status, session_count, created_at")
                    .eq("user_id", user_id)
                )
                if subject_id:
                    query = query.eq("subject_id", subject_id)
                return query.order("date", desc=True).execute()

            records = db_ops.read("list attendance records", _query).data or []
        except DependencyIncompatible as exc:
            if not _is_missing_session_index_error(exc.cause or exc):
                raise
            _mark_session_index_unavailable()
            supports_slots = False
    if records is None:
        def _legacy_query():
            query = (
                db.table("attendance_records")
                .select(_legacy_record_columns())
                .eq("user_id", user_id)
            )
            if subject_id:
                query = query.eq("subject_id", subject_id)
            return query.order("date", desc=True).execute()

        records = db_ops.read("list legacy attendance records", _legacy_query).data or []
        for rec in records:
            rec.setdefault("session_index", 0)
    return {"records": records}


@router.get("/records/today")
def get_today_records(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    target_date: str | None = None,
):
    if target_date:
        try:
            d = _date.fromisoformat(target_date)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid date format. Use YYYY-MM-DD.")
    else:
        d = today_local()

    supports_slots = _session_index_supported()
    records = None
    if supports_slots:
        try:
            records = db_ops.read(
                "list today's attendance records",
                lambda: (
                    db.table("attendance_records")
                    .select("subject_id, status, date, session_index")
                    .eq("user_id", user_id)
                    .eq("date", d.isoformat())
                    .execute()
                ),
            ).data or []
        except DependencyIncompatible as exc:
            if not _is_missing_session_index_error(exc.cause or exc):
                raise
            _mark_session_index_unavailable()
            supports_slots = False
    if records is None:
        records = db_ops.read(
            "list today's legacy attendance records",
            lambda: (
                db.table("attendance_records")
                .select("subject_id, status, date")
                .eq("user_id", user_id)
                .eq("date", d.isoformat())
                .execute()
            ),
        ).data or []
        for rec in records:
            rec.setdefault("session_index", 0)
    return {"date": d.isoformat(), "records": records}
