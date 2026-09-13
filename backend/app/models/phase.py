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


class PhaseCreate(BaseModel):
    semester_id: str
    name: str
    start_date: date
    end_date: date
    target_pct: int = Field(default=85, ge=0, le=100)


class PhasePatch(BaseModel):
    name: str | None = None
    start_date: date | None = None
    end_date: date | None = None
    target_pct: int | None = Field(default=None, ge=0, le=100)
    is_active: bool | None = None
