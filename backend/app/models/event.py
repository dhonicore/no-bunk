from pydantic import BaseModel
from datetime import date, datetime


class Event(BaseModel):
    id: str
    semester_id: str
    title: str
    date: date
    category: str = "general"
    notes: str = ""
    created_at: datetime | None = None


class EventCreate(BaseModel):
    semester_id: str
    title: str
    date: date
    category: str = "general"
    notes: str = ""
