from datetime import date
from fastapi import APIRouter
from app.core import db_ops
from app.core.database import get_db
from app.core.time import today_local

router = APIRouter(prefix="/api/upcoming", tags=["upcoming"])


@router.get("/{semester_id}")
def get_upcoming(semester_id: str):
    db = get_db()
    today = today_local()

    events_result = db_ops.read(
        "list upcoming events",
        lambda: (
            db.table("events")
            .select("title, date, category, notes")
            .eq("semester_id", semester_id)
            .order("date")
            .limit(1000)
            .execute()
        ),
    )

    holidays_result = db_ops.read(
        "list upcoming holidays",
        lambda: (
            db.table("holidays")
            .select("date, name")
            .eq("semester_id", semester_id)
            .order("date")
            .limit(500)
            .execute()
        ),
    )

    items = []

    for e in events_result.data or []:
        event_date = e["date"]
        if isinstance(event_date, str):
            event_date = date.fromisoformat(event_date)
        if event_date < today:
            continue
        # exhibition suppresses classes just like IAT/exam; label it as such.
        item_type = "exam" if e["category"] in ("iat", "exam", "exhibition") else "event"
        item = {
            "date": e["date"],
            "title": e["title"],
            "type": item_type,
        }
        if e.get("notes") and "End date:" in e["notes"]:
            # Match the schedule engine's parsing exactly: only the first
            # whitespace-delimited token after "End date:" is a date.
            try:
                end_date_str = e["notes"].split("End date:")[1].strip().split()[0]
            except (IndexError, AttributeError):
                end_date_str = ""
            if end_date_str:
                item["end_date"] = end_date_str
        items.append(item)

    for h in holidays_result.data or []:
        hol_date = h["date"]
        if isinstance(hol_date, str):
            hol_date = date.fromisoformat(hol_date)
        if hol_date < today:
            continue
        items.append({
            "date": h["date"],
            "title": h["name"],
            "type": "holiday",
        })

    items.sort(key=lambda x: x["date"])

    return {"items": items}
