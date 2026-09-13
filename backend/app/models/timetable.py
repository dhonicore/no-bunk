from pydantic import BaseModel, Field
from datetime import date, time, datetime


class TimetableEntry(BaseModel):
    id: str
    semester_id: str
    section: str
    batch: str | None = None
    day_of_week: int = Field(ge=0, le=6)  # 0=Mon .. 6=Sun
    subject_id: str
    start_time: time
    end_time: time
    room: str = ""
    is_lab: bool = False
    created_at: datetime | None = None


class TimetableEntryCreate(BaseModel):
    semester_id: str
    section: str
    batch: str | None = None
    day_of_week: int = Field(ge=0, le=6)
    subject_id: str
    start_time: time
    end_time: time
    room: str = ""
    is_lab: bool = False


class TimetableEntryBulk(BaseModel):
    entries: list[TimetableEntryCreate]
