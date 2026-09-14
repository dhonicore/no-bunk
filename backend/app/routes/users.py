import logging

from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id, get_auth_claims
from app.models.user import UserPatch

router = APIRouter(prefix="/api/users", tags=["users"])

logger = logging.getLogger(__name__)


def _is_email_conflict(error: Exception) -> bool:
    """
    True when the DB rejected an INSERT because the email is taken.

    Detected from the Postgres unique-violation (code 23505) naming the
    users_email_key constraint — the same shape supabase-py surfaces as
    postgrest.APIError. Duck-typed (getattr) so it works across client
    versions. The unique constraint is load-bearing here: under RLS the
    colliding row is invisible to this user, so the constraint — not a
    pre-INSERT SELECT — is the only reliable conflict signal.
    """
    text = str(getattr(error, "message", "")) + str(error)
    if "users_email_key" in text:
        return True
    return getattr(error, "code", None) == "23505" and "email" in text.lower()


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


def ensure_user_exists(db, user_id: str, claims: dict) -> dict:
    """
    Return the user's row, creating it on first login.

    This is the single provisioning point for the whole API: every
    user-scoped route calls it instead of SELECT-and-404, so the
    invariant "valid auth ⇒ user row exists" always holds.

    Only INSERTs when no row exists, so existing users are never
    modified or duplicated. The INSERT satisfies RLS
    (WITH CHECK auth.uid() = id) because id comes from the verified JWT.
    Retries the SELECT if a concurrent request wins the INSERT race.

    If the email is already registered under a different id (e.g. a
    leftover seed/dev row), the unique constraint rejects the INSERT:
    that is translated to 409 Conflict — never a duplicate row, never
    silent deletion, never an overwrite. An administrator resolves it
    with a one-time data merge; see MIGRATION_NOTES in the repo.
    """
    try:
        result = db.table("users").select("*").eq("id", user_id).execute()
    except Exception as e:
        logger.warning("ensure_user_exists SELECT failed for %s: %s", user_id, e)
        raise HTTPException(status_code=500, detail=f"Failed to fetch user: {e}")
    if result.data:
        return result.data[0]

    provision = _provision_defaults(user_id, claims, db)
    insert_error: Exception | None = None
    try:
        created = (
            db.table("users")
            .insert(provision)
            .execute()
        )
        if created.data:
            logger.info("provisioned first-time user %s", user_id)
            return created.data[0]
    except Exception as e:
        if _is_email_conflict(e):
            logger.warning(
                "provisioning blocked for %s: email %s already registered under a different id",
                user_id, provision["email"],
            )
            raise HTTPException(
                status_code=409,
                detail=(
                    "This login's email address is already registered to a "
                    "different user account. Please sign in with the original "
                    "account, or ask an administrator to merge the accounts."
                ),
            )
        insert_error = e  # concurrent request may have inserted first — re-read below

    try:
        result = db.table("users").select("*").eq("id", user_id).execute()
    except Exception as e:
        logger.warning("ensure_user_exists re-read failed for %s: %s", user_id, e)
        raise HTTPException(status_code=500, detail=f"Failed to fetch user: {e}")
    if result.data:
        return result.data[0]
    logger.warning("provisioning failed for %s: insert error: %s", user_id, insert_error)
    raise HTTPException(status_code=500, detail=f"Failed to provision user: {insert_error}")


@router.get("/me")
def get_user(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    return ensure_user_exists(db, user_id, get_auth_claims(request))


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
    ensure_user_exists(db, user_id, get_auth_claims(request))
    try:
        result = db.table("users").update(updates).eq("id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update user: {e}")
    if not result.data:
        raise HTTPException(status_code=404, detail="User not found")
    return {"message": "user updated", "user": result.data[0]}
