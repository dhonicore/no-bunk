from pydantic import BaseModel, Field
from datetime import date, time, datetime


class Phase(BaseModel):
    id: str
    semester_id: str
    name: str
    start_date: date
    end_date: date
    target_pct: int = Field(default=85, ge=0, le=100)
    is_active: bool = False
    created_at: datetime | None = None
