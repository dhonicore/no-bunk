from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id, get_auth_claims
from app.routes.users import ensure_user_exists
from app.services.semester import baseline_as_of_date, load_semester_context
from app.core.time import today_local

router = APIRouter(prefix="/api/onboarding", tags=["onboarding"])


@router.get("/scheduled-counts")
def get_scheduled_counts(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
    section: str | None = None,
    batch: str | None = None,
):
    """
    Calculate how many classes have been scheduled for each subject
    from semester start through the baseline coverage cutoff, for the
    given section/batch.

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

    user_section = section or user.get("section", "A")
    user_batch = batch or user.get("batch")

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
