from fastapi import APIRouter
from app.core import db_ops
from app.core.database import get_db

router = APIRouter(prefix="/api/subjects", tags=["subjects"])


@router.get("/semester/{semester_id}")
def get_subjects(semester_id: str):
    db = get_db()
    result = db_ops.read(
        "list subjects",
        lambda: (
            db.table("subjects")
            .select("id, semester_id, name, code, is_lab")
            .eq("semester_id", semester_id)
            .order("name")
            .limit(1000)
            .execute()
        ),
    )
    return {"subjects": result.data or []}
