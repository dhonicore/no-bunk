"""Combined home payload: 1 HTTP call replaces the dashboard fan-out.

Replaces 4-5 sequential/parallel requests:
  - GET /api/dashboard
  - GET /api/forecast/today
  - GET /api/forecast/semester
  - GET /api/forecast/upcoming?days=7
  - GET /api/forecast/today?target_date=<yesterday> (folded to pending_yesterday)

DB budget: 3 queries total (baselines + records in parallel, phases via
resolve_targets). Semester context is cached. Everything else is pure
engine math over the same context. Old endpoints are kept until the
frontend switches.
"""

from datetime import timedelta as _timedelta

from fastapi import APIRouter, Depends, HTTPException, Request
from supabase import Client

from app.core.auth import get_auth_claims, get_current_user_id
from app.core.database import get_user_db
from app.routes.users import ensure_user_exists
from app.services import attendance as engine
from app.services.semester import (
    baseline_covers_date,
    baseline_cutoffs,
    blackout_title_for,
    compose_totals,
    count_records_after_cutoffs,
    get_executor,
    load_semester_context,
)
from app.services.target import resolve_targets
from app.core.time import today_local

router = APIRouter(prefix="/api/home", tags=["home"])


@router.get("")
def get_home(
    request: Request,
    user_id: str = Depends(get_current_user_id),
    db: Client = Depends(get_user_db),
):
    user = ensure_user_exists(db, user_id, get_auth_claims(request))
    user_target = user.get("attendance_target", 85)
    semester_id = user.get("semester_id")
    section = user.get("section", "A")
    batch = user.get("batch")

    if not semester_id:
        return {
            "dashboard": {
                "overall_percentage": 0,
                "total_conducted": 0,
                "total_present": 0,
                "total_bunks_left": 0,
                "danger_count": 0,
                "total_subjects": 0,
                "target": 85.0,
                "status_target": 85.0,
                "planning_target": 85.0,
                "subjects": [],
            },
            "today": {"date": today_local().isoformat(), "classes": [], "is_holiday": False},
            "semester": {"subjects": [], "overall": {}},
            "upcoming": {"days": []},
            "pending_yesterday": False,
            "yesterday_unmarked_count": 0,
        }

    try:
        ctx = load_semester_context(db, semester_id)
    except ValueError:
        raise HTTPException(status_code=404, detail="Semester not found")

    today = today_local()
    yesterday = today - _timedelta(days=1)

    def _fetch_baselines():
        try:
            return (
                db.table("attendance_baselines")
                .select("subject_id, conducted, present, as_of_date")
                .eq("user_id", user_id)
                .execute()
            ).data or []
        except Exception:
            return []

    def _fetch_records():
        try:
            return (
                db.table("attendance_records")
                .select("subject_id, status, date, session_count")
                .eq("user_id", user_id)
                .execute()
            ).data or []
        except Exception:
            return []

    pool = get_executor()
    baselines_future = pool.submit(_fetch_baselines)
    records_future = pool.submit(_fetch_records)
    floor, _goal, phase = resolve_targets(db, user_target, semester_id, today)
    baselines_result = baselines_future.result()
    records_result = records_future.result()
    y_baselines = {
        b["subject_id"]: b for b in baselines_result if b.get("subject_id")
    }

    status_target = float(floor)
    planning_target = float(user_target) if user_target > 0 else 85.0

    subject_ids = [s["id"] for s in ctx.subjects]
    totals = compose_totals(subject_ids, baselines_result, records_result)

    cutoffs = baseline_cutoffs(baselines_result)
    _future_map = count_records_after_cutoffs(records_result, cutoffs)

    # ── Recorded-status maps (today + yesterday) from the same records ──
    recorded_today: dict[str, str] = {}
    recorded_yesterday: dict[str, str] = {}
    today_iso = today.isoformat()
    yesterday_iso = yesterday.isoformat()
    for r in records_result or []:
        if r.get("status") == "cancelled":
            continue
        sid = r.get("subject_id")
        if not sid:
            continue
        if r.get("date") == today_iso and sid not in recorded_today:
            if r.get("status") in ("present", "absent"):
                recorded_today[sid] = r["status"]
        elif r.get("date") == yesterday_iso and sid not in recorded_yesterday:
            if r.get("status") in ("present", "absent"):
                recorded_yesterday[sid] = r["status"]

    # ── Dashboard part (same shape as GET /api/dashboard) ──
    baseline_map: dict = {b["subject_id"]: b for b in baselines_result}
    subject_stats = []
    for subject in ctx.subjects:
        sid = subject["id"]
        bl = baseline_map.get(sid, {"conducted": 0, "present": 0})
        fr = _future_map.get(sid, {"conducted": 0, "present": 0})
        stats = engine.subject_attendance(
            baseline_conducted=bl["conducted"],
            baseline_present=bl["present"],
            future_conducted=fr["conducted"],
            future_present=fr["present"],
            target_pct=status_target,
            planning_target=planning_target,
        )
        subject_stats.append({
            "subject_id": sid,
            "name": subject["name"],
            "is_lab": subject.get("is_lab", False),
            "below_target": engine.is_below_target(
                stats["total_present"], stats["total_conducted"], planning_target
            ),
            **stats,
        })
    overall = engine.overall_attendance(subject_stats)
    dashboard = {
        **overall,
        "target": planning_target,
        "status_target": status_target,
        "planning_target": planning_target,
        "phase": {
            "name": phase.get("name", "Semester") if phase else "Semester",
            "start_date": phase.get("start_date", "") if phase else "",
            "end_date": phase.get("end_date", "") if phase else "",
            "target_pct": phase.get("target_pct", 85) if phase else 85,
        },
        "subjects": subject_stats,
    }

    # ── Today part (same shape as GET /api/forecast/today) ──
    today_classes = engine.resolve_today_schedule(
        target_date=today,
        base_day_of_week=today.weekday(),
        entries=ctx.entries,
        holidays=ctx.holidays,
        overrides=ctx.overrides,
        section=section,
        batch=batch,
        subject_map=ctx.subject_map,
        blackout_dates=ctx.blackout_dates,
    )
    today_out = []
    for cls in today_classes:
        sid = cls.get("subject_id", "")
        present = totals.get(sid, {}).get("present", 0)
        conducted = totals.get(sid, {}).get("conducted", 0)
        verdict = engine.can_bunk_next(present, conducted, planning_target)
        rec = recorded_today.get(sid)
        today_out.append({
            "subject_id": sid,
            "subject_name": cls.get("subject_name", ""),
            "is_lab": cls.get("is_lab", False),
            "start_time": cls.get("start_time", ""),
            "end_time": cls.get("end_time", ""),
            "room": cls.get("room", ""),
            "batch": cls.get("batch"),
            "recorded_status": rec if rec in ("present", "absent") else None,
            "current_percentage": verdict["current_percentage"],
            "after_skip_percentage": verdict["after_skip_percentage"],
            "can_bunk_today": verdict["can_bunk_today"],
            "below_target": verdict["below_target"],
            "reason": verdict["reason"],
        })
    is_holiday = engine.is_holiday(today, ctx.holidays)
    in_blackout = today in ctx.blackout_dates
    effective_dow = engine.effective_day_of_week(today, today.weekday(), ctx.overrides)
    today_payload = {
        "date": today_iso,
        "section": section,
        "batch": batch,
        "is_holiday": bool(is_holiday),
        "is_blackout": bool(in_blackout),
        "blackout_title": blackout_title_for(ctx, today) if in_blackout else None,
        "effective_day": engine.day_of_week_name(effective_dow) if effective_dow is not None else None,
        "is_override": effective_dow is not None and effective_dow != today.weekday(),
        "target": planning_target,
        "status_target": status_target,
        "planning_target": planning_target,
        "classes": today_out,
    }

    # ── Semester part (same shape as GET /api/forecast/semester) ──
    remaining_counts = ctx.remaining_counts(section, batch, today)
    next_by_subject: dict[str, dict] = {}
    for sess in ctx.remaining_sessions(section, batch, today):
        sid = sess.get("subject_id", "")
        if sid and sid not in next_by_subject:
            next_by_subject[sid] = sess
    subjects_out = []
    sum_present = sum_conducted = sum_remaining = 0
    for s in sorted(ctx.subjects, key=lambda x: x.get("name", "")):
        sid = s["id"]
        present = totals.get(sid, {}).get("present", 0)
        conducted = totals.get(sid, {}).get("conducted", 0)
        remaining = remaining_counts.get(sid, 0)
        current = engine.subject_attendance(
            conducted, present, 0, 0, status_target, planning_target=planning_target
        )
        fc = engine.semester_forecast(present, conducted, remaining, planning_target)
        verdict = engine.can_bunk_next(present, conducted, planning_target)
        nxt = next_by_subject.get(sid)
        subjects_out.append({
            "subject_id": sid,
            "name": s.get("name", ""),
            "is_lab": s.get("is_lab", False),
            "present": present,
            "conducted": conducted,
            "current_percentage": current["percentage"],
            "status": current["status"],
            "status_target": status_target,
            "planning_target": planning_target,
            "has_data": fc["has_data"],
            "remaining_classes": fc["remaining_classes"],
            "max_future_absences": fc["max_future_absences"],
            "required_remaining_attendance": fc["required_remaining_attendance"],
            "attainable": fc["attainable"],
            "best_final_percentage": fc["best_final_percentage"],
            "worst_final_percentage": fc["worst_final_percentage"],
            "final_percentage_if_using_budget": fc["final_percentage_if_using_budget"],
            "can_bunk_today": verdict["can_bunk_today"],
            "after_skip_percentage": verdict["after_skip_percentage"],
            "below_target": verdict["below_target"],
            "next_class": (
                {
                    "date": nxt["date"],
                    "start_time": nxt.get("start_time", ""),
                    "end_time": nxt.get("end_time", ""),
                    "room": nxt.get("room", ""),
                }
                if nxt
                else None
            ),
        })
        sum_present += present
        sum_conducted += conducted
        sum_remaining += remaining
    overall_fc = engine.overall_forecast(sum_present, sum_conducted, sum_remaining, planning_target)
    overall_fc["status_target"] = status_target
    overall_fc["planning_target"] = planning_target
    semester_payload = {
        "target": planning_target,
        "status_target": status_target,
        "planning_target": planning_target,
        "phase": dashboard["phase"],
        "semester": {
            "id": semester_id,
            "start_date": ctx.start_date.isoformat(),
            "end_date": ctx.end_date.isoformat(),
        },
        "as_of": today_iso,
        "subjects": subjects_out,
        "overall": overall_fc,
    }

    # ── Upcoming part (7 days, same shape as GET /api/forecast/upcoming) ──
    out_days = []
    for offset in range(1, 8):
        resolved = today + _timedelta(days=offset)
        classes = engine.resolve_today_schedule(
            target_date=resolved,
            base_day_of_week=resolved.weekday(),
            entries=ctx.entries,
            holidays=ctx.holidays,
            overrides=ctx.overrides,
            section=section,
            batch=batch,
            subject_map=ctx.subject_map,
            blackout_dates=ctx.blackout_dates,
        )
        is_h = engine.is_holiday(resolved, ctx.holidays)
        in_b = resolved in ctx.blackout_dates
        eff = engine.effective_day_of_week(resolved, resolved.weekday(), ctx.overrides)
        out_days.append({
            "date": resolved.isoformat(),
            "section": section,
            "batch": batch,
            "is_holiday": bool(is_h),
            "is_blackout": bool(in_b),
            "blackout_title": blackout_title_for(ctx, resolved) if in_b else None,
            "effective_day": engine.day_of_week_name(eff) if eff is not None else None,
            "is_override": eff is not None and eff != resolved.weekday(),
            "target": planning_target,
            "status_target": status_target,
            "planning_target": planning_target,
            "classes": classes,
        })
    upcoming_payload = {"days": out_days}

    # ── Yesterday nudge (folds history-day:<yesterday> into a bool) ──
    y_classes = engine.resolve_today_schedule(
        target_date=yesterday,
        base_day_of_week=yesterday.weekday(),
        entries=ctx.entries,
        holidays=ctx.holidays,
        overrides=ctx.overrides,
        section=section,
        batch=batch,
        subject_map=ctx.subject_map,
        blackout_dates=ctx.blackout_dates,
    )
    y_is_holiday = engine.is_holiday(yesterday, ctx.holidays)
    y_in_blackout = yesterday in ctx.blackout_dates
    if y_is_holiday or y_in_blackout or not y_classes:
        pending_yesterday = False
        y_unmarked = 0
    else:
        # A class covered by the aggregate onboarding baseline is already
        # counted; it is not "unmarked" and must not produce a nudge that
        # History will refuse to edit. baseline_covers_date is the same
        # canonical rule the write path uses (legacy NULL included).
        def _covered(subject_id: str) -> bool:
            return baseline_covers_date(y_baselines.get(subject_id), yesterday)

        y_unmarked = sum(
            1
            for c in y_classes
            if recorded_yesterday.get(c.get("subject_id")) is None
            and not _covered(c.get("subject_id", ""))
        )
        pending_yesterday = y_unmarked > 0

    return {
        "dashboard": dashboard,
        "today": today_payload,
        "semester": semester_payload,
        "upcoming": upcoming_payload,
        "pending_yesterday": pending_yesterday,
        "yesterday_unmarked_count": y_unmarked,
        "yesterday_date": yesterday_iso,
    }
