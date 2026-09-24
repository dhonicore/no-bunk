from pydantic import BaseModel, Field
from datetime import date, datetime
from enum import Enum
from uuid import UUID


class OverrideType(str, Enum):
    REPLACE_DAY = "replace_day"
    CUSTOM = "custom"
    OFF = "off"
    CANCEL_SUBJECT = "cancel_subject"


class TimetableOverride(BaseModel):
    id: str
    semester_id: str
    override_date: date
    override_type: OverrideType
    target_day_of_week: int | None = Field(default=None, ge=0, le=6)
    subject_id: UUID | None = None
    notes: str = ""
    created_at: datetime | None = None


class TimetableOverrideCreate(BaseModel):
    semester_id: str
    override_date: date
    override_type: OverrideType
    target_day_of_week: int | None = Field(default=None, ge=0, le=6)
    subject_id: UUID | None = None
    notes: str = ""
