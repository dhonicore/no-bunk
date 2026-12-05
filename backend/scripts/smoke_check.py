#!/usr/bin/env python3
"""Controlled post-deployment smoke test.

Read-only by default. With ``--allow-write`` it performs one Present → verify →
Undo cycle on a DISPOSABLE account, then verifies the record is gone. Never
run it with a real student's token.

Environment:
    NOBUNK_SMOKE_API_URL   e.g. https://nobunk-v2.onrender.com
    NOBUNK_SMOKE_TOKEN     access token for the disposable account
    NOBUNK_SMOKE_DISPOSABLE=1  required for --allow-write

Exit codes: 0 = pass, 1 = failure. Tokens are never printed.
"""

from __future__ import annotations

import argparse
import os
import sys
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import httpx

LOCAL_TZ = ZoneInfo("Asia/Kolkata")


def _fail(message: str) -> int:
    print(f"SMOKE FAILED: {message}")
    return 1


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--allow-write", action="store_true")
    args = parser.parse_args()

    base = os.environ.get("NOBUNK_SMOKE_API_URL", "").rstrip("/")
    token = os.environ.get("NOBUNK_SMOKE_TOKEN", "")
    if not base or not token:
        return _fail("NOBUNK_SMOKE_API_URL and NOBUNK_SMOKE_TOKEN are required")
    if args.allow_write and os.environ.get("NOBUNK_SMOKE_DISPOSABLE") != "1":
        return _fail("--allow-write requires NOBUNK_SMOKE_DISPOSABLE=1")

    headers = {"Authorization": f"Bearer {token}"}
    with httpx.Client(base_url=base, headers=headers, timeout=20.0) as client:
        health = client.get("/api/health")
        if health.status_code != 200:
            return _fail(f"/api/health returned {health.status_code}")

        ready = client.get("/api/ready")
        if ready.status_code != 200:
            return _fail(f"/api/ready returned {ready.status_code}: {ready.text[:200]}")
        ready_body = ready.json()
        if ready_body.get("status") not in ("ready", "degraded"):
            return _fail(f"/api/ready status={ready_body.get('status')!r}")

        me = client.get("/api/users/me")
        if me.status_code != 200:
            return _fail(f"/api/users/me returned {me.status_code}")
        profile = me.json()
        if not profile.get("semester_id"):
            return _fail("smoke account has no semester")
        if not profile.get("onboarded"):
            return _fail("smoke account is not onboarded")

        home = client.get("/api/home")
        if home.status_code != 200:
            return _fail(f"/api/home returned {home.status_code}")
        if "dashboard" not in home.json():
            return _fail("/api/home payload is missing dashboard")

        forecast = client.get("/api/forecast/semester")
        if forecast.status_code != 200:
            return _fail(f"/api/forecast/semester returned {forecast.status_code}")

        records = client.get("/api/attendance/records")
        if records.status_code != 200:
            return _fail(f"/api/attendance/records returned {records.status_code}")

        if not args.allow_write:
            print("SMOKE PASSED (read-only)")
            return 0

        # Find a recent past day with an editable scheduled class. The
        # disposable account's own baseline and schedule are authoritative.
        baselines = client.get("/api/attendance/baseline")
        if baselines.status_code != 200:
            return _fail(f"/api/attendance/baseline returned {baselines.status_code}")
        editable_from = {
            b["subject_id"]: b.get("editable_from")
            for b in baselines.json().get("baselines", [])
            if b.get("subject_id")
        }
        chosen = None
        today = datetime.now(LOCAL_TZ).date()
        for offset in range(0, 15):
            day = (today - timedelta(days=offset)).isoformat()
            resp = client.get(f"/api/forecast/today?target_date={day}")
            if resp.status_code != 200:
                return _fail(f"/api/forecast/today?target_date={day} returned {resp.status_code}")
            body = resp.json()
            if body.get("is_holiday") or body.get("is_blackout"):
                continue
            for cls in body.get("classes") or []:
                subject_id = cls.get("subject_id")
                if not subject_id:
                    continue
                if cls.get("recorded_status") is not None:
                    continue
                boundary = editable_from.get(subject_id)
                if boundary is not None and day < boundary:
                    continue
                chosen = (day, subject_id)
                break
            if chosen:
                break
        if chosen is None:
            print("SMOKE PASSED (read-only; no editable recent class to exercise)")
            return 0

        day, subject_id = chosen
        marked = client.post(
            "/api/attendance/record",
            json={"subject_id": subject_id, "date": day, "status": "present"},
        )
        if marked.status_code != 200:
            return _fail(f"mark returned {marked.status_code}")

        after = client.get(f"/api/forecast/today?target_date={day}")
        if after.status_code != 200:
            return _fail(f"verify forecast returned {after.status_code}")
        recorded = next(
            (c.get("recorded_status") for c in after.json().get("classes", [])
             if c.get("subject_id") == subject_id),
            None,
        )
        if recorded != "present":
            return _fail(f"mark was not visible after write (recorded_status={recorded!r})")

        undone = client.delete(
            "/api/attendance/record",
            params={"subject_id": subject_id, "date": day},
        )
        if undone.status_code != 200 or not undone.json().get("deleted"):
            return _fail(f"undo returned {undone.status_code} {undone.text[:200]}")

        final = client.get(f"/api/forecast/today?target_date={day}")
        if final.status_code != 200:
            return _fail(f"final verify returned {final.status_code}")
        recorded = next(
            (c.get("recorded_status") for c in final.json().get("classes", [])
             if c.get("subject_id") == subject_id),
            None,
        )
        if recorded is not None:
            return _fail(f"undo did not clear the record (recorded_status={recorded!r})")

    print("SMOKE PASSED (write cycle on disposable account)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
