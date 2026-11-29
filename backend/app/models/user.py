import logging
from pydantic import BaseModel, Field, field_validator
from datetime import datetime

logger = logging.getLogger(__name__)

VALID_TARGETS = {75, 80, 85}


class User(BaseModel):
    id: str
    email: str
    name: str = ""
    section: str = "A"
    batch: str = "A2"
    attendance_target: int = Field(default=85, ge=0, le=100)
    onboarded: bool = False
    semester_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


class UserCreate(BaseModel):
    email: str
    name: str = ""
    section: str = "A"
    batch: str = "A2"
    attendance_target: int = Field(default=85, ge=0, le=100)
    semester_id: str | None = None


class CohortUpdate(BaseModel):
    """Section/batch chosen during onboarding, persisted before any counts."""

    section: str = Field(min_length=1, max_length=16)
    batch: str | None = Field(default=None, max_length=16)


class UserPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=16)
    attendance_target: int | None = Field(default=None, ge=0, le=100)
    # Accepted for backwards compatibility but IGNORED by the route: only
    # a successful POST /api/attendance/baseline may flip this server-side.
    onboarded: bool | None = None
    # section/batch are deliberately NOT patchable: cohort changes must go
    # through set_cohort, which validates them against the timetable.
    # semester_id is deliberately NOT patchable: enrollment is provisioned by
    # the server and changing it client-side would point a user at another
    # semester's timetable/targets while keeping their attendance rows.


    @field_validator("attendance_target")
    @classmethod
    def _validate_target(cls, v: int | None) -> int | None:
        if v is not None and v not in VALID_TARGETS:
            logger.warning("invalid attendance_target %d, falling back to 85", v)
            return 85
        return v
