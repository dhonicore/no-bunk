from concurrent.futures import ThreadPoolExecutor
from datetime import date as _date

from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id, get_auth_claims
from app.routes.users import ensure_user_exists
from app.services.attendance import (
    subject_attendance,
    overall_attendance,
)
from app.services.semester import (
    baseline_cutoffs,
    count_records_after_cutoffs,
    load_semester_context,
)
from app.routes.forecast import _resolve_target, _fetch_active_phase_by_date
from app.services.target import resolve_floor_and_goal

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def get_dashboard(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    # ── Fetch user (provisioning first-time users) ─────────────
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    user_target = user.get("attendance_target", 85)
    semester_id = user.get("semester_id")

    if not semester_id:
        return {
            "overall_percentage": 0,
            "total_conducted": 0,
            "total_present": 0,
            "total_bunks_left": 0,
            "danger_count": 0,
            "total_subjects": 0,
            "target": 85.0,
            "status_target": 85.0,
            "planning_target": 85.0,
            "subjects": [],
        }

    # ── Fetch shared semester data + user-specific data ─────
    # Reuse the semester context cache for subjects (shared, immutable).
    # Fetch phases + user-specific data in parallel.
    def _fetch_phase():
        # Fetch phase by date (not is_active flag) for display.
        today = _date.today()
        try:
            phase_result = (
                db.table("phases")
                .select("name, start_date, end_date, target_pct")
                .eq("semester_id", semester_id)
                .lte("start_date", today.isoformat())
                .gte("end_date", today.isoformat())
                .execute()
            )
            if phase_result.data:
                return phase_result.data[0]
        except Exception:
            pass
        return None

    def _fetch_baselines():
        try:
            return (
                db.table("attendance_baselines")
                .select("subject_id, conducted, present, as_of_date")
                .eq("user_id", user_id)
                .execute()
            ).data
        except Exception:
            return []

    def _fetch_records():
        try:
            return (
                db.table("attendance_records")
                .select("subject_id, status, date")
                .eq("user_id", user_id)
                .execute()
            ).data
        except Exception:
            return []

    # Semester context provides subjects (cached, shared across requests).
    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    subjects = ctx.subjects

    if not subjects:
        return {
            "overall_percentage": 0,
            "total_conducted": 0,
            "total_present": 0,
            "total_bunks_left": 0,
            "danger_count": 0,
            "total_subjects": 0,
            "target": 85.0,
            "status_target": 85.0,
            "planning_target": 85.0,
            "subjects": [],
        }

    # Phase + baselines + records in parallel (3 independent queries).
    with ThreadPoolExecutor(max_workers=3) as pool:
        phase_future = pool.submit(_fetch_phase)
        baselines_future = pool.submit(_fetch_baselines)
        records_future = pool.submit(_fetch_records)
        phase = phase_future.result()
        baselines_result = baselines_future.result()
        records_result = records_future.result()

    # Two targets, two roles:
    #   status_target   = floor (phase target) → eligibility (status/danger)
    #   planning_target = raw user target      → planning (can_bunk/needs)
    # `goal` (max(user_target, floor)) is captured but deliberately NOT
    # used: approved design is planning_target = raw user target, no clamp.
    # `target` in the response stays = the user's stored preference.
    today = _date.today()
    floor, goal = resolve_floor_and_goal(db, user_target, semester_id, today)
    status_target = float(floor)
    planning_target = float(user_target) if user_target > 0 else 85.0

    # ── Build maps from user-specific data ──────────────────
    baseline_map: dict = {b["subject_id"]: b for b in baselines_result}

    # Attendance records only count when they fall strictly AFTER their own
    # subject's baseline cutoff (record.date > baseline.as_of_date). The
    # cutoff is per subject — a global date filter would wrongly drop records
    # for subjects that have no baseline or a shorter coverage window.
    cutoffs = baseline_cutoffs(baselines_result)
    future_map: dict[str, dict] = count_records_after_cutoffs(records_result, cutoffs)

    # ── Calculate per-subject stats ──────────────────────────
    subject_stats = []
    for subject in subjects:
        sid = subject["id"]
        bl = baseline_map.get(sid, {"conducted": 0, "present": 0})
        fr = future_map.get(sid, {"conducted": 0, "present": 0})

        stats = subject_attendance(
            baseline_conducted=bl["conducted"],
            baseline_present=bl["present"],
            future_conducted=fr["conducted"],
            future_present=fr["present"],
            target_pct=status_target,
            planning_target=planning_target,
        )

        subject_stats.append({
            "subject_id": sid,
            "name": subject["name"],
            "is_lab": subject.get("is_lab", False),
            **stats,
        })

    # ── Calculate overall ────────────────────────────────────
    overall = overall_attendance(subject_stats)

    return {
        **overall,
        "target": planning_target,
        "status_target": status_target,
        "planning_target": planning_target,
        "phase": {
            "name": phase.get("name", "Semester") if phase else "Semester",
            "start_date": phase.get("start_date", "") if phase else "",
            "end_date": phase.get("end_date", "") if phase else "",
            "target_pct": phase.get("target_pct", 85) if phase else 85,
        },
        "subjects": subject_stats,
    }
