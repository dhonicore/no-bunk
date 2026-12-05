import logging

from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core.database import get_user_db
from app.core.errors import DependencyError
from app.core import db_ops
from app.core.auth import get_current_user_id, get_auth_claims
from app.routes.users import ensure_user_exists
from app.models.user import CohortUpdate
from app.services.semester import baseline_as_of_date, load_semester_context
from app.core.time import today_local

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])
logger = logging.getLogger(__name__)


@router.post("/cohort")
def set_cohort(
    payload: CohortUpdate,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    """
    Persist the student's chosen section/batch BEFORE any attendance counts
    are calculated. ``scheduled-counts`` and ``POST /attendance/baseline``
    both read the stored values, so they cannot disagree about the cohort.

    Values are validated against the user's own semester timetable; a client
    cannot store an arbitrary cohort or one that has no sessions.
    """
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    semester_id = user.get("semester_id")
    if not semester_id:
        raise HTTPException(status_code=400, detail="User has no semester assigned")

    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    section_entries = [e for e in ctx.entries if e.get("section") == payload.section]
    if not section_entries:
        raise HTTPException(
            status_code=400,
            detail="Section is not part of this semester's timetable",
        )
    valid_batches = {e.get("batch") for e in section_entries if e.get("batch") is not None}
    if payload.batch is None:
        # users.batch is NOT NULL in the schema; accepting None here would
        # reach Postgres and surface as a 500. Fail with a validation error.
        raise HTTPException(
            status_code=400,
            detail="Select a batch for this section",
        )
    if payload.batch not in valid_batches:
        raise HTTPException(
            status_code=400,
            detail="Batch is not part of this section's timetable",
        )

    try:
        result = db_ops.write(
            "save cohort",
            lambda: (
                db.table("users")
                .update({"section": payload.section, "batch": payload.batch})
                .eq("id", user_id)
                .execute()
            ),
        )
    except DependencyError:
        raise
    except Exception as e:
        logger.warning("Failed to save cohort for %s: %s", user_id, type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to save cohort")
    if result.data:
        return {"section": payload.section, "batch": payload.batch}
    try:
        recheck = (
            db.table("users")
            .select("section, batch")
            .eq("id", user_id)
            .execute()
        )
    except Exception as e:
        logger.warning("Failed to re-read cohort for %s: %s", user_id, e)
        raise HTTPException(status_code=500, detail="Failed to fetch user")
    row = recheck.data[0] if recheck.data else None
    if (row is None or row.get("section") != payload.section
            or row.get("batch") != payload.batch):
        raise HTTPException(status_code=503, detail="User profile temporarily unavailable")
    return {"section": payload.section, "batch": payload.batch}


@router.get("/scheduled-counts")
def get_scheduled_counts(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    """
    Calculate how many classes have been scheduled for each subject
    from semester start through the baseline coverage cutoff, for the
    authenticated user's STORED section/batch (set by POST /cohort).

    The cutoff is the last class day strictly BEFORE today (the same
    value POST /api/attendance/baseline stores as as_of_date): a baseline
    entered here covers attendance already completed, while today's
    classes stay unmarked and are recorded individually in the app.
    Counts beyond the cutoff would make `conducted` claim coverage the
    baseline does not have.

    Reuses the existing timetable resolution engine.
    Labs count as 1 class (not 2 hours).
    TYL entries are excluded when the batch has a lab that day.
    """
    # ── Fetch user (provisioning first-time users) ─────────────
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    semester_id = user.get("semester_id")
    if not semester_id:
        raise HTTPException(status_code=400, detail="User has no semester assigned")

    # Section/batch always come from the authenticated user's row. Client
    # supplied values must never select a different cohort's schedule.
    user_section = user.get("section", "A")
    user_batch = user.get("batch")

    # ── Load the single schedule context ─────────────────────
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    semester_start = ctx.start_date
    today = today_local()
    counts_through = baseline_as_of_date(ctx, user_section, user_batch, today)

    if today < semester_start:
        return {
            "semester_start": semester_start.isoformat(),
            "today": today.isoformat(),
            "counts_through": counts_through.isoformat(),
            "subjects": [],
        }

    subjects = ctx.subjects
    if not subjects:
        return {
            "semester_start": semester_start.isoformat(),
            "today": today.isoformat(),
            "counts_through": counts_through.isoformat(),
            "subjects": [],
        }

    # ── Count scheduled classes per subject via the engine ───
    # Same source as remaining_classes: blackouts, holidays,
    # overrides and lab-batch resolution all apply. Labs count as
    # 1 class (one timetable row = one session).
    subject_counts = ctx.past_counts(user_section, user_batch, counts_through)

    # ── Build response ───────────────────────────────────────
    result_subjects = []
    for s in subjects:
        result_subjects.append({
            "subject_id": s["id"],
            "name": s["name"],
            "is_lab": s.get("is_lab", False),
            "scheduled_count": subject_counts.get(s["id"], 0),
        })

    return {
        "semester_start": semester_start.isoformat(),
        "today": today.isoformat(),
        "counts_through": counts_through.isoformat(),
        "subjects": result_subjects,
    }
