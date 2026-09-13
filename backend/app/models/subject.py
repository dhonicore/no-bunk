from pydantic import BaseModel
from datetime import datetime


class Subject(BaseModel):
    id: str
    semester_id: str
    name: str
    code: str | None = None
    is_lab: bool = False
    created_at: datetime | None = None


class SubjectCreate(BaseModel):
    semester_id: str
    name: str
    code: str | None = None
    is_lab: bool = False
