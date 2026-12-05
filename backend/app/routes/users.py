import logging

from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core import db_ops
from app.core.database import get_user_db
from app.core.errors import DependencyError
from app.core.auth import get_current_user_id, get_auth_claims
from app.models.user import UserPatch

router = APIRouter(prefix="/api/users", tags=["users"])

logger = logging.getLogger(__name__)

# Explicit projections: future PII columns must not leak through these APIs.
USER_COLUMNS = "id, email, name, section, batch, attendance_target, onboarded, semester_id"


def _public_user(row: dict) -> dict:
    """Whitelist the user fields the frontend actually consumes."""
    return {key: row.get(key) for key in (
        "id", "email", "name", "section", "batch", "attendance_target", "onboarded", "semester_id"
    )}


def _is_email_conflict(error: Exception) -> bool:
    """
    True when the DB rejected an INSERT because the email is taken.

    Detected from the Postgres unique-violation (code 23505) naming the
    users_email_key constraint — the same shape supabase-py surfaces as
    postgrest.APIError. Duck-typed (getattr) so it works across client
    versions. A pre-INSERT SELECT is not a reliable conflict signal:
    under RLS the colliding row is invisible to this caller.
    """
    text = str(getattr(error, "message", "")) + str(error)
    if "users_email_key" in text:
        return True
    return getattr(error, "code", None) == "23505" and "email" in text.lower()


def _latest_semester_id(db) -> str | None:
    """Return the most recently created semester, or None if there are none.

    A failed read raises: provisioning a user with ``semester_id = NULL``
    because the lookup failed would leave them unable to use the product and
    is indistinguishable from "no semester exists".
    """
    result = db_ops.read(
        "load latest semester",
        lambda: (
            db.table("semester_config")
            .select("id")
            .order("created_at", desc=True)
            .execute()
        ),
    )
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


_CONFLICT_DETAIL = (
    "This login's email address is already registered to a "
    "different user account. Please sign in with the original "
    "account, or ask an administrator to merge the accounts."
)


def ensure_user_exists(db, user_id: str, claims: dict) -> dict:
    """
    Return the caller's own user row, creating it on first login.

    This is the single provisioning point for the whole API: every
    user-scoped route calls it instead of SELECT-and-404, so the
    invariant "valid auth ⇒ user row exists" always holds.

    Only INSERTs when no row exists, so existing users are never
    modified or duplicated. The INSERT satisfies RLS
    (WITH CHECK auth.uid() = id) because id comes from the verified JWT.
    Retries the SELECT if a concurrent request wins the INSERT race.

    There is deliberately NO automatic cross-id account adoption. A
    same-email row under a different id is a conflict (409), resolved
    out of band with the documented service-role procedure in
    backend/docs/MANUAL_merge_stale_user.md. Application code
    must never update or delete a row whose id differs from the
    authenticated user's id.
    """
    try:
        result = db_ops.read(
            "load user",
            lambda: db.table("users").select(USER_COLUMNS).eq("id", user_id).execute(),
        )
    except Exception as e:
        logger.warning("ensure_user_exists SELECT failed for %s: %s", user_id, type(e).__name__)
        raise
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
                "provisioning blocked for %s: email already registered under a different id",
                user_id,
            )
            raise HTTPException(status_code=409, detail=_CONFLICT_DETAIL)
        insert_error = e  # concurrent request may have inserted first — re-read below

    try:
        result = db_ops.read(
            "re-read user",
            lambda: db.table("users").select(USER_COLUMNS).eq("id", user_id).execute(),
        )
    except Exception as e:
        logger.warning("ensure_user_exists re-read failed for %s: %s", user_id, type(e).__name__)
        raise
    if result.data:
        return result.data[0]
    logger.warning("provisioning failed for %s: insert error: %s", user_id, insert_error)
    raise HTTPException(status_code=500, detail="Failed to provision user")


@router.get("/me")
def get_user(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    return _public_user(user)


@router.patch("/me")
def patch_user(
    payload: UserPatch,
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    updates = {
        k: v
        for k, v in payload.model_dump().items()
        if v is not None and k != "onboarded"
    }
    if not updates:
        return {"message": "no changes"}
    ensure_user_exists(db, user_id, get_auth_claims(request))
    try:
        result = db_ops.write(
            "update user",
            lambda: db.table("users").update(updates).eq("id", user_id).execute(),
        )
    except DependencyError:
        raise
    except Exception as e:
        logger.warning("Failed to update user %s: %s", user_id, type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to update user")
    if result.data:
        return {"message": "user updated", "user": _public_user(result.data[0])}
    try:
        recheck = db_ops.read(
            "re-read user after update",
            lambda: db.table("users").select(USER_COLUMNS).eq("id", user_id).execute(),
        )
    except DependencyError:
        raise
    except Exception as e:
        logger.warning("Failed to re-read user %s after update: %s", user_id, type(e).__name__)
        raise HTTPException(status_code=500, detail="Failed to fetch user")
    row = recheck.data[0] if recheck.data else None
    if row is None or not all(row.get(k) == v for k, v in updates.items()):
        # The user is authenticated and was provisioned above; an empty or
        # stale re-read is a transient consistency problem, not "not found".
        raise HTTPException(status_code=503, detail="User profile temporarily unavailable")
    return {"message": "user updated", "user": _public_user(row)}
