from pydantic import BaseModel, Field, field_validator
from datetime import datetime

VALID_TARGETS = {75, 80, 85}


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
            raise ValueError(
                f"attendance_target must be one of {sorted(VALID_TARGETS)}"
            )
        return v
