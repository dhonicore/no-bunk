from fastapi import APIRouter, HTTPException
from app.core.database import get_db
from app.models.semester import SemesterConfigCreate

router = APIRouter(prefix="/api/semesters", tags=["semesters"])


@router.post("")
def create_semester(payload: SemesterConfigCreate):
    db = get_db()
    result = db.table("semester_config").insert({
        "name": payload.name,
        "start_date": payload.start_date.isoformat(),
        "end_date": payload.end_date.isoformat(),
    }).execute()
    return {"message": "semester created", "data": result.data[0]}


@router.get("")
def list_semesters():
    db = get_db()
    result = db.table("semester_config").select("*").order("created_at", desc=True).execute()
    return {"semesters": result.data}


@router.get("/{semester_id}")
def get_semester(semester_id: str):
    db = get_db()
    result = db.table("semester_config").select("*").eq("id", semester_id).execute()
    if not result.data:
        raise HTTPException(status_code=404, detail="Semester not found")
    return result.data[0]
