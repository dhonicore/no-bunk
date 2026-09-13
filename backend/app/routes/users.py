from fastapi import APIRouter, HTTPException, Depends
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id
from app.models.user import UserPatch

router = APIRouter(prefix="/api/users", tags=["users"])


@router.get("/me")
def get_user(
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    result = db.table("users").select("*").eq("id", user_id).execute()
    if not result.data:
        raise HTTPException(status_code=404, detail="User not found")
    return result.data[0]


@router.patch("/me")
def patch_user(
    payload: UserPatch,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not updates:
        return {"message": "no changes"}
    result = db.table("users").update(updates).eq("id", user_id).execute()
    if not result.data:
        raise HTTPException(status_code=404, detail="User not found")
    return {"message": "user updated", "user": result.data[0]}
