from fastapi import APIRouter
from app.core.database import get_db
from app.models.event import EventCreate

router = APIRouter(prefix="/api/events", tags=["events"])


@router.post("")
def create_event(payload: EventCreate):
    db = get_db()
    result = db.table("events").insert({
        "semester_id": payload.semester_id,
        "title": payload.title,
        "date": payload.date.isoformat(),
        "category": payload.category,
        "notes": payload.notes,
    }).execute()
    return {"message": "event created", "data": result.data[0]}


@router.get("/semester/{semester_id}")
def get_events(semester_id: str):
    db = get_db()
    result = (
        db.table("events")
        .select("*")
        .eq("semester_id", semester_id)
        .order("date")
        .execute()
    )
    return {"events": result.data}


@router.delete("/{event_id}")
def delete_event(event_id: str):
    db = get_db()
    db.table("events").delete().eq("id", event_id).execute()
    return {"message": "event deleted"}
