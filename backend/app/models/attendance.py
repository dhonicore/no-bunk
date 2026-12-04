from pydantic import BaseModel, Field, field_validator, model_validator
from datetime import date, datetime
from enum import Enum


class AttendanceStatus(str, Enum):
    PRESENT = "present"
    ABSENT = "absent"
    CANCELLED = "cancelled"


class AttendanceBaseline(BaseModel):
    id: str
    user_id: str
    subject_id: str
    conducted: int = Field(default=0, ge=0)
    present: int = Field(default=0, ge=0)
    as_of_date: date | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class AttendanceBaselineCreate(BaseModel):
    subject_id: str = Field(min_length=1, max_length=64)
    conducted: int = Field(default=0, ge=0)
    present: int = Field(default=0, ge=0)

    @model_validator(mode="after")
    def validate_present_lte_conducted(self):
        if self.present > self.conducted:
            raise ValueError(
                f"present ({self.present}) cannot exceed conducted ({self.conducted})"
            )
        return self


class AttendanceBaselineBulk(BaseModel):
    baselines: list[AttendanceBaselineCreate] = Field(max_length=100)


class AttendanceRecordCreate(BaseModel):
    subject_id: str = Field(min_length=1, max_length=64)
    date: date
    status: AttendanceStatus
    # Slot discriminator for same-day double sessions (Friday Java x2).
    # 0 = day aggregate (current UI behavior, covers all sessions);
    # >= 1 = a single slot. Unique key is (user, subject, date, session_index).
    session_index: int = Field(default=0, ge=0, le=7)

    @field_validator("status")
    @classmethod
    def _reject_cancelled(cls, v: AttendanceStatus) -> AttendanceStatus:
        # "cancelled" is a server-managed schedule state, never a user mark.
        # Accepting it would silently erase attendance via upsert.
        if v == AttendanceStatus.CANCELLED:
            raise ValueError("status must be present or absent")
        return v


class AttendanceRecordBulk(BaseModel):
    records: list[AttendanceRecordCreate] = Field(max_length=100)
