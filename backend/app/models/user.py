from pydantic import BaseModel, Field
from datetime import datetime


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


class UserPatch(BaseModel):
    name: str | None = None
    section: str | None = None
    batch: str | None = None
    attendance_target: int | None = Field(default=None, ge=0, le=100)
    onboarded: bool | None = None
    semester_id: str | None = None
