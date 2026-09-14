from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id, get_auth_claims
from app.models.user import UserPatch

router = APIRouter(prefix="/api/users", tags=["users"])


def _latest_semester_id(db) -> str | None:
    """Return the most recently created semester, or None if there are none."""
    try:
        result = (
            db.table("semester_config")
            .select("id")
            .order("created_at", desc=True)
            .execute()
        )
    except Exception:
        return None
    rows = result.data or []
    return rows[0]["id"] if rows else None


def _provision_defaults(user_id: str, claims: dict, db) -> dict:
    """Build the row for a first-time user. Never called for existing users."""
    email = claims.get("email") or f"{user_id}@placeholder.invalid"
    metadata = claims.get("user_metadata") or {}
    name = metadata.get("name") or metadata.get("full_name") or ""
    return {
        "id": user_id,
        "email": email,
        "name": name,
        "section": "A",
        "batch": "A2",
        "attendance_target": 85,
        "onboarded": False,
        "semester_id": _latest_semester_id(db),
    }


def _get_or_create_user(db, user_id: str, claims: dict) -> dict:
    """
    Return the user's row, creating it on first login.

    Only INSERTs when no row exists, so existing users are never
    modified or duplicated. The INSERT satisfies RLS
    (WITH CHECK auth.uid() = id) because id comes from the verified JWT.
    Retries the SELECT if a concurrent request wins the INSERT race.
    """
    try:
        result = db.table("users").select("*").eq("id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch user: {e}")
    if result.data:
        return result.data[0]

    try:
        created = (
            db.table("users")
            .insert(_provision_defaults(user_id, claims, db))
            .execute()
        )
        if created.data:
            return created.data[0]
    except Exception:
        pass  # concurrent request may have inserted first — re-read below

    try:
        result = db.table("users").select("*").eq("id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to fetch user: {e}")
    if result.data:
        return result.data[0]
    raise HTTPException(status_code=500, detail="Failed to provision user")


@router.get("/me")
def get_user(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    return _get_or_create_user(db, user_id, get_auth_claims(request))


@router.patch("/me")
def patch_user(
    payload: UserPatch,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if not updates:
        return {"message": "no changes"}
    _get_or_create_user(db, user_id, get_auth_claims(request))
    try:
        result = db.table("users").update(updates).eq("id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update user: {e}")
    if not result.data:
        raise HTTPException(status_code=404, detail="User not found")
    return {"message": "user updated", "user": result.data[0]}
