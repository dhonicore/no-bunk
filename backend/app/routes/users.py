import logging
from datetime import date as _date

from fastapi import APIRouter, HTTPException, Depends, Request
from supabase import Client
from app.core.database import get_user_db
from app.core.auth import get_current_user_id, get_auth_claims
from app.models.user import UserPatch
from app.services.semester import load_semester_context
from app.services.target import resolve_floor_and_goal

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


def _none_owned(db, table: str, user_id: str) -> bool:
    """True when the fresh identity owns no rows in table (merge precondition)."""
    try:
        result = db.table(table).select("id").eq("user_id", user_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to check {table}: {e}")
    return not (result.data or [])


def _adopt_visible_row(db, user_id: str, stale: dict, claims: dict, provision: dict) -> dict:
    """
    Merge a VISIBLE same-email row (different id) into the canonical identity.

    Runs only when RLS already lets this caller SEE the stale row, so no
    privilege is gained. Ownership is proven by the verified JWT email
    claim matching the stale row's email. Every step preserves data:
    children are re-pointed (never deleted), the stale row is deleted
    only after it is childless, and any failure surfaces as 500 with the
    failing step — a retry converges (all steps tolerate 0 matches).

    The canonical row inherits the stale profile — including `onboarded`
    and `semester_id` — so redirects use the canonical record's state.
    """
    stale_id = stale["id"]
    temp_email = f"adopt-{user_id}@placeholder.invalid"

    # Guard: fresh identity must own nothing (FK integrity implies this,
    # but verify — a conflict here needs manual merging, never overwrite).
    if not _none_owned(db, "attendance_records", user_id) or not _none_owned(
        db, "attendance_baselines", user_id
    ):
        logger.warning("adoption blocked for %s: fresh identity owns rows", user_id)
        raise HTTPException(status_code=409, detail=_CONFLICT_DETAIL)

    # 1. Free the email on the stale row.
    try:
        db.table("users").update({"email": temp_email}).eq("id", stale_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to adopt account (step 1): {e}")

    # 2. Insert the canonical row, inheriting the stale profile.
    metadata = claims.get("user_metadata") or {}
    canonical = {
        "id": user_id,
        "email": provision["email"],
        "name": (
            claims.get("name")
            or metadata.get("name")
            or metadata.get("full_name")
            or stale.get("name", "")
        ),
        "section": stale.get("section", "A"),
        "batch": stale.get("batch", "A2"),
        "attendance_target": stale.get("attendance_target", 85),
        "onboarded": bool(stale.get("onboarded", False)),
        "semester_id": stale.get("semester_id") or provision.get("semester_id"),
    }
    try:
        created = db.table("users").insert(canonical).execute()
    except Exception as e:
        # A crashed earlier attempt may have already inserted it.
        try:
            existing = db.table("users").select("*").eq("id", user_id).execute()
        except Exception:
            existing = None
        if existing is not None and existing.data:
            return existing.data[0]
        raise HTTPException(status_code=500, detail=f"Failed to adopt account (step 2): {e}")
    if not created.data:
        raise HTTPException(status_code=500, detail="Failed to adopt account (step 2): empty insert")

    # 3. Re-point children to the canonical id (never deleted).
    try:
        db.table("attendance_records").update({"user_id": user_id}).eq("user_id", stale_id).execute()
        db.table("attendance_baselines").update({"user_id": user_id}).eq("user_id", stale_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to adopt account (step 3): {e}")

    # 4. Delete the emptied stale row.
    try:
        db.table("users").delete().eq("id", stale_id).execute()
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to adopt account (step 4): {e}")

    logger.info("adopted stale user %s into canonical %s", stale_id, user_id)
    try:
        final = db.table("users").select("*").eq("id", user_id).execute()
        if final.data:
            return final.data[0]
    except Exception:
        pass
    return canonical


_CONFLICT_DETAIL = (
    "This login's email address is already registered to a "
    "different user account. Please sign in with the original "
    "account, or ask an administrator to merge the accounts."
)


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
    leftover seed/dev row) AND that row is visible to this caller, it is
    adopted via _adopt_visible_row: children re-pointed, stale row
    removed, canonical profile (incl. onboarded) inherited — data
    preserved, never duplicated, never silently dropped. If the row is
    invisible (RLS), the unique constraint rejects the INSERT and that
    becomes 409 Conflict; an administrator resolves it with the one-time
    merge in backend/migrations/MANUAL_merge_stale_user.md.
    """
    try:
        result = db.table("users").select("*").eq("id", user_id).execute()
    except Exception as e:
        logger.warning("ensure_user_exists SELECT failed for %s: %s", user_id, e)
        raise HTTPException(status_code=500, detail=f"Failed to fetch user: {e}")
    if result.data:
        return result.data[0]

    provision = _provision_defaults(user_id, claims, db)

    # Same-email row with a different id? If RLS lets us see it, adopt it
    # (proves ownership via verified JWT email; merges, never duplicates).
    # If invisible, fall through to INSERT → 23505 → 409 below.
    if not provision["email"].endswith("@placeholder.invalid"):
        try:
            same_email = db.table("users").select("*").eq("email", provision["email"]).execute()
        except Exception:
            same_email = None
        visibles = [r for r in ((same_email.data or []) if same_email else []) if r.get("id") != user_id]
        if visibles:
            return _adopt_visible_row(db, user_id, visibles[0], claims, provision)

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
            raise HTTPException(status_code=409, detail=_CONFLICT_DETAIL)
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
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    # Add computed target_floor and target_goal for frontend
    semester_id = user.get("semester_id")
    user_target = user.get("attendance_target", 85)
    if semester_id:
        try:
            ctx = load_semester_context(db, semester_id)
            floor, goal = resolve_floor_and_goal(db, user_target, semester_id, _date.today())
            user["target_floor"] = floor
            user["target_goal"] = goal
        except Exception:
            user["target_floor"] = float(user_target) if user_target > 0 else 85.0
            user["target_goal"] = user["target_floor"]
    else:
        user["target_floor"] = float(user_target) if user_target > 0 else 85.0
        user["target_goal"] = user["target_floor"]
    return user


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
