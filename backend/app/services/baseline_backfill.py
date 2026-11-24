"""
Backfill of attendance_baselines.as_of_date for LEGACY rows (NULL).

Why this exists
---------------
Migration 006 added `as_of_date` but did not rewrite rows created before it.
A NULL row is ambiguous data: the dashboard cannot apply the cutoff invariant

    records count only when record.date > baseline.as_of_date

to it, so its pre-onboarding attendance keeps being counted a second time from
attendance_records. NULL must never be silently read as "covers nothing".

How a date is derived (deterministic, no guessing)
--------------------------------------------------
Legacy baselines were submitted by the onboarding flow, which sent
`conducted = scheduled_count` computed by the SAME schedule engine, through
the student's onboarding day C (= baseline created_at, local Asia/Kolkata
date). Therefore:

    scheduled_counts(semester_start .. cutoff) == baseline.conducted

for the cutoff the baseline actually represents. Candidates are the session
days in [semester_start, C]. Session counts are non-decreasing across days,
so after a subject's last session several days can carry the same counts —
each baseline row is resolved on its own (as_of_date is per subject):

  - exactly one matching day      → that day is the cutoff;
  - several matching days, but no record of that subject between them
    → the cutoffs are equivalent for every number the app reports, so the
    LATEST such day is taken (the onboarding cutoff);
  - all-zero conducted            → cutoff = semester_start - 1 (covers
    nothing);
  - no match, or a record falls between matching days → AMBIGUOUS: never
    invent a date, queue the row in baseline_as_of_review.

The classification is pure (resolve_backfill_cutoff) so it is unit-tested
offline; run_backfill() only adds DB reads/writes around it.
"""

from datetime import date as _date
from datetime import timedelta as _timedelta

from app.services.semester import (
    SemesterContext,
    baseline_created_date,
    load_semester_context,
)

REVIEW_TABLE = "baseline_as_of_review"


def resolve_backfill_cutoff(
    conducted: dict[str, int],
    scheduled_through: dict[_date, dict[str, int]],
    semester_start: _date,
    blocking_dates: set[_date] | None = None,
) -> _date | None:
    """
    The session day whose scheduled counts equal the baseline's conducted
    vector; semester_start - 1 when the baseline covers nothing; None when the
    choice is genuinely ambiguous (manual review — never guess).

    Args:
        conducted: subject_id → baseline.conducted (one row, or a vector).
        scheduled_through: candidate session day → cumulative per-subject
            session counts from semester_start through that day (inclusive).
        semester_start: semester start (for the all-zero "covers nothing" case).
        blocking_dates: days this subject already has attendance records on.
            Counts go flat after a subject's last session, so several days can
            match — but two cutoffs that exclude exactly the same records ARE
            the same cutoff. With blocking dates given, that harmless
            ambiguity resolves to the LATEST matching day (the onboarding
            cutoff); any record between two candidates makes it real → None.
            None (default) = treat every multi-day match as ambiguous.
    """
    target = {sid: int(n or 0) for sid, n in conducted.items()}
    if not target or all(n == 0 for n in target.values()):
        return semester_start - _timedelta(days=1)

    matches = [
        day
        for day, counts in sorted(scheduled_through.items())
        if all(counts.get(sid, 0) == n for sid, n in target.items())
    ]
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1 and blocking_dates is not None:
        low, high = matches[0], matches[-1]
        # The baseline covers its cutoff day INCLUSIVELY. A record on `low`
        # is excluded by both candidates, so it cannot distinguish them; a
        # record in (low, high] is included by `low` but excluded by `high`
        # and therefore makes the choice real.
        hit = any(low < d <= high for d in blocking_dates if d is not None)
        if not hit:
            return high
    # 0 matches = baseline no longer reproducible from the current schedule;
    # >1 = the counts cannot pin down a day that provably changes nothing.
    # Both need a human.
    return None


def cumulative_session_counts(
    ctx: SemesterContext, section: str, batch: str | None, start: _date, end: _date
) -> dict[_date, dict[str, int]]:
    """
    For every session day in [start, end]: the cumulative per-subject session
    counts from the semester start through that day (inclusive).
    """
    if end < start:
        return {}
    cumulative: dict[_date, dict[str, int]] = {}
    running: dict[str, int] = {}
    for sess in ctx.sessions_between(start, end, section, batch):
        try:
            day = _date.fromisoformat(sess.get("date", ""))
        except ValueError:
            continue
        sid = sess.get("subject_id", "")
        if not sid:
            continue
        running[sid] = running.get(sid, 0) + 1
        cumulative[day] = dict(running)
    return cumulative


def plan_backfill(db, user_rows_resolver=None) -> dict:
    """
    Classify every legacy (as_of_date IS NULL) baseline row.

    Returns {"updates": [...], "review": [...], "pending": int} where each
    update carries the cutoff to write and each review entry carries a reason.
    Read-only: nothing is written.
    """
    try:
        rows = (
            db.table("attendance_baselines")
            .select("id, user_id, subject_id, conducted, present, as_of_date, created_at")
            .execute()
            .data
            or []
        )
    except Exception as e:
        return {"updates": [], "review": [], "pending": 0, "error": f"failed to read baselines: {e}"}

    pending = [r for r in rows if not r.get("as_of_date")]
    updates: list[dict] = []
    review: list[dict] = []

    by_user: dict[str, list[dict]] = {}
    for r in pending:
        by_user.setdefault(r.get("user_id") or "", []).append(r)

    for user_id, user_rows in by_user.items():
        def _flag(reason: str) -> None:
            for r in user_rows:
                review.append({
                    "baseline_id": r.get("id"),
                    "user_id": user_id,
                    "subject_id": r.get("subject_id"),
                    "reason": reason,
                    "baseline_created_at": r.get("created_at"),
                    "conducted": r.get("conducted"),
                })

        if not user_id:
            _flag("baseline row has no user_id")
            continue

        try:
            user = db.table("users").select("*").eq("id", user_id).execute().data
        except Exception:
            user = None
        if not user:
            _flag("user row not found")
            continue

        semester_id = user[0].get("semester_id")
        if not semester_id:
            _flag("user has no semester — cannot resolve a schedule")
            continue

        try:
            ctx = load_semester_context(db, semester_id)
        except Exception:
            ctx = None
        if ctx is None:
            _flag("semester not found — cannot resolve a schedule")
            continue

        created_dates = [baseline_created_date(r.get("created_at")) for r in user_rows]
        if any(d is None for d in created_dates):
            _flag("missing/invalid created_at — no creation day to derive from")
            continue
        cutoff_day = min(created_dates)  # earliest insert = the onboarding moment

        # Record days decide whether a multi-day count match actually matters
        # (see resolve_backfill_cutoff): only a record inside the matching
        # window can make two candidate cutoffs differ.
        try:
            recs = (
                db.table("attendance_records")
                .select("subject_id, date")
                .eq("user_id", user_id)
                .execute()
                .data
                or []
            )
        except Exception:
            recs = []
        record_dates: dict[str, set[_date]] = {}
        for rec in recs:
            sid = rec.get("subject_id")
            try:
                day = _date.fromisoformat(str(rec.get("date") or "")[:10])
            except ValueError:
                continue
            record_dates.setdefault(sid, set()).add(day)

        scheduled_through = cumulative_session_counts(
            ctx,
            user[0].get("section") or "A",
            user[0].get("batch"),
            ctx.start_date,
            cutoff_day,
        )
        # Resolve PER SUBJECT: as_of_date is a per-subject row, so a subject
        # whose counts still reproduce gets its cutoff even when another
        # subject's data is unreproducible (and vice versa).
        for r in user_rows:
            sid = r.get("subject_id")
            cutoff = resolve_backfill_cutoff(
                {sid: int(r.get("conducted") or 0)},
                scheduled_through,
                ctx.start_date,
                blocking_dates=record_dates.get(sid, set()),
            )
            if cutoff is None:
                review.append({
                    "baseline_id": r.get("id"),
                    "user_id": user_id,
                    "subject_id": sid,
                    "reason": (
                        "no session day is reproducible from this baseline's conducted count "
                        f"(conducted={r.get('conducted')}, {len(scheduled_through)} candidate day(s) "
                        f"up to {cutoff_day}, {len(record_dates.get(sid, set()))} existing record(s)) — "
                        "resolve as_of_date manually"
                    ),
                    "baseline_created_at": r.get("created_at"),
                    "conducted": r.get("conducted"),
                })
                continue
            updates.append({
                "baseline_id": r.get("id"),
                "user_id": user_id,
                "subject_id": sid,
                "as_of_date": cutoff.isoformat(),
                "created_at": r.get("created_at"),
            })

    return {"updates": updates, "review": review, "pending": len(pending)}


def run_backfill(db, apply: bool = False) -> dict:
    """
    Classify legacy rows and (apply=True) write the deterministic cutoffs.

    Ambiguous rows are recorded in baseline_as_of_review (never updated).
    Returns the plan plus what was actually written.
    """
    plan = plan_backfill(db)
    result = {
        "pending": plan.get("pending", 0),
        "updates": plan.get("updates"),
        "review": plan.get("review"),
        "applied": [],
        "review_written": [],
        "errors": [],
    }
    if plan.get("error"):
        result["errors"].append(plan["error"])
        return result

    if not apply:
        return result

    for u in result["updates"]:
        try:
            db.table("attendance_baselines").update(
                {"as_of_date": u["as_of_date"]}
            ).eq("id", u["baseline_id"]).execute()
            result["applied"].append(u)
        except Exception as e:
            result["errors"].append(f"update {u['baseline_id']} failed: {e}")

    if result["review"]:
        try:
            existing = {
                r.get("baseline_id")
                for r in (db.table(REVIEW_TABLE).select("baseline_id").execute().data or [])
            }
        except Exception as e:
            existing = set()
            result["errors"].append(f"could not read {REVIEW_TABLE}: {e}")
        for row in result["review"]:
            if row["baseline_id"] in existing:
                continue
            try:
                db.table(REVIEW_TABLE).insert({
                    "baseline_id": row["baseline_id"],
                    "user_id": row["user_id"],
                    "subject_id": row["subject_id"],
                    "reason": row["reason"],
                    "baseline_created_at": row.get("baseline_created_at"),
                    "conducted": row.get("conducted"),
                }).execute()
                result["review_written"].append(row)
            except Exception as e:
                result["errors"].append(f"review insert {row['baseline_id']} failed: {e}")

    return result
