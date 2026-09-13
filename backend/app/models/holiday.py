from pydantic import BaseModel
from datetime import date, datetime


class Holiday(BaseModel):
    id: str
    semester_id: str
    date: date
    name: str
    created_at: datetime | None = None


class HolidayCreate(BaseModel):
    semester_id: str
    date: date
    name: str
