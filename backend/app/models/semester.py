from pydantic import BaseModel, Field
from datetime import date, datetime


class SemesterConfig(BaseModel):
    id: str
    name: str
    start_date: date
    end_date: date
    created_at: datetime | None = None
    updated_at: datetime | None = None


class SemesterConfigCreate(BaseModel):
    name: str
    start_date: date
    end_date: date
