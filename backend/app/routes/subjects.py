from fastapi import APIRouter, HTTPException
from app.core.database import get_db
from app.models.subject import SubjectCreate

router = APIRouter(prefix="/api/subjects", tags=["subjects"])


@router.post("")
def create_subject(subject: SubjectCreate):
    db = get_db()
    result = db.table("subjects").insert({
        "semester_id": subject.semester_id,
        "name": subject.name,
        "code": subject.code,
        "is_lab": subject.is_lab,
    }).execute()
    return {"message": "subject created", "data": result.data[0]}


@router.get("/semester/{semester_id}")
def get_subjects(semester_id: str):
    db = get_db()
    result = (
        db.table("subjects")
        .select("*")
        .eq("semester_id", semester_id)
        .order("name")
        .execute()
    )
    return {"subjects": result.data}


@router.delete("/{subject_id}")
def delete_subject(subject_id: str):
    db = get_db()
    db.table("subjects").delete().eq("id", subject_id).execute()
    return {"message": "subject deleted"}
