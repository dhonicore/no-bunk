from fastapi import APIRouter, HTTPException
from app.core.database import get_db
from app.models.phase import PhaseCreate, PhasePatch

router = APIRouter(prefix="/api/phases", tags=["phases"])


@router.post("")
def create_phase(payload: PhaseCreate):
    db = get_db()
    result = db.table("phases").insert({
        "semester_id": payload.semester_id,
        "name": payload.name,
        "start_date": payload.start_date.isoformat(),
        "end_date": payload.end_date.isoformat(),
        "target_pct": payload.target_pct,
    }).execute()
    return {"message": "phase created", "data": result.data[0]}


@router.get("/semester/{semester_id}")
def get_phases(semester_id: str):
    db = get_db()
    result = (
        db.table("phases")
        .select("*")
        .eq("semester_id", semester_id)
        .order("start_date")
        .execute()
    )
    return {"phases": result.data}


@router.patch("/{phase_id}")
def patch_phase(phase_id: str, payload: PhasePatch):
    db = get_db()
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}

    # If activating a phase, deactivate all others in the same semester first
    if updates.get("is_active"):
        phase_row = db.table("phases").select("semester_id").eq("id", phase_id).execute()
        if phase_row.data:
            sid = phase_row.data[0]["semester_id"]
            db.table("phases").update({"is_active": False}).eq("semester_id", sid).execute()

    if updates:
        db.table("phases").update(updates).eq("id", phase_id).execute()
    return {"message": "phase updated"}


@router.delete("/{phase_id}")
def delete_phase(phase_id: str):
    db = get_db()
    db.table("phases").delete().eq("id", phase_id).execute()
    return {"message": "phase deleted"}
