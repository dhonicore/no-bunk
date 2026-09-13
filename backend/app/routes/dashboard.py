from fastapi import APIRouter, HTTPException, Depends
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id
from app.services.attendance import (
    subject_attendance,
    overall_attendance,
    resolve_target,
)

router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


@router.get("")
def get_dashboard(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    # ── Fetch user ───────────────────────────────────────────
    try:
        user_result = db.table("users").select("*").eq("id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch user: {e}")

    if not user_result.data:
        raise HTTPException(status_code=404, detail="User not found")

    user = user_result.data[0]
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
            "subjects": [],
        }

    # ── Fetch active phase ───────────────────────────────────
    phase_target = None
    try:
        phase_result = (
            db.table("phases")
            .select("target_pct")
            .eq("semester_id", semester_id)
            .eq("is_active", True)
            .execute()
        )
        if phase_result.data:
            phase_target = phase_result.data[0].get("target_pct")
    except Exception:
        pass  # phases table may not exist yet; fall back to user target

    target = resolve_target(phase_target, user_target)

    # ── Fetch subjects ───────────────────────────────────────
    try:
        subjects_result = (
            db.table("subjects")
            .select("*")
            .eq("semester_id", semester_id)
            .order("name")
            .execute()
        )
        subjects = subjects_result.data
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch subjects: {e}")

    if not subjects:
        return {
            "overall_percentage": 0,
            "total_conducted": 0,
            "total_present": 0,
            "total_bunks_left": 0,
            "danger_count": 0,
            "total_subjects": 0,
            "subjects": [],
        }

    # ── Fetch baselines ──────────────────────────────────────
    baseline_map: dict = {}
    try:
        baselines_result = (
            db.table("attendance_baselines")
            .select("subject_id, conducted, present")
            .eq("user_id", user_id)
            .execute()
        )
        baseline_map = {b["subject_id"]: b for b in baselines_result.data}
    except Exception:
        pass  # no baselines yet; all subjects start at 0

    # ── Fetch future records ─────────────────────────────────
    future_map: dict[str, dict] = {}
    try:
        records_result = (
            db.table("attendance_records")
            .select("subject_id, status")
            .eq("user_id", user_id)
            .execute()
        )
        for rec in records_result.data:
            sid = rec["subject_id"]
            st = rec["status"]
            if sid not in future_map:
                future_map[sid] = {"conducted": 0, "present": 0}
            if st == "cancelled":
                continue
            future_map[sid]["conducted"] += 1
            if st == "present":
                future_map[sid]["present"] += 1
    except Exception:
        pass  # no records yet; all future counts stay 0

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
            target_pct=target,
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
        "target": target,
        "subjects": subject_stats,
    }
