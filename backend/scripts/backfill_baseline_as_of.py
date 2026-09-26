#!/usr/bin/env python3
"""Backfill attendance_baselines.as_of_date for legacy (NULL) rows.

Dry-run by default: classifies every legacy baseline row and prints the cutoff
it would write, or the review reason when no unique cutoff exists. Nothing is
written unless --apply is passed.

Usage (from the backend directory, or anywhere):

    python3 scripts/backfill_baseline_as_of.py            # dry run
    python3 scripts/backfill_baseline_as_of.py --apply    # write + queue review

Needs SUPABASE_SERVICE_ROLE_KEY in backend/.env (or the environment): legacy
rows belong to other users, so RLS would hide them from the anon/publishable
key that the app uses.

See app/services/baseline_backfill.py for the derivation rules, and
migrations/008_baseline_as_of_review.sql for the review table this writes to.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

try:
    from dotenv import load_dotenv

    # CWD-independent: always read backend/.env, without overriding the shell.
    load_dotenv(BACKEND_DIR / ".env")
except ImportError:  # pragma: no cover - dotenv is optional at import time
    pass

from app.services.baseline_backfill import run_backfill  # noqa: E402


def _print_report(result: dict, apply: bool) -> None:
    updates = result.get("updates") or []
    review = result.get("review") or []
    applied = result.get("applied") or []
    errors = result.get("errors") or []

    print(f"legacy rows (as_of_date IS NULL): {result.get('pending', 0)}")
    print(f"{'written' if apply else 'would update'}: {len(applied) if apply else len(updates)}")
    for u in (applied if apply else updates):
        print(f"  {u['baseline_id']}  user={u['user_id']}  subject={u['subject_id']}  as_of={u['as_of_date']}")

    print(f"{'queued for review' if apply else 'ambiguous (need review)'}: {len(review)}")
    for r in review:
        print(f"  {r['baseline_id']}  user={r['user_id']}  subject={r['subject_id']}  reason={r['reason']}")

    for e in errors:
        print(f"ERROR: {e}", file=sys.stderr)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--apply", action="store_true", help="write cutoffs (default: dry run)")
    parser.add_argument("--json", action="store_true", help="emit the result as JSON")
    args = parser.parse_args(argv)

    url = (os.environ.get("SUPABASE_URL") or "").strip()
    service_key = (os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or "").strip()
    if not url:
        print("ERROR: SUPABASE_URL is not set (backend/.env).", file=sys.stderr)
        return 2
    if not service_key:
        print(
            "ERROR: SUPABASE_SERVICE_ROLE_KEY is not set. Legacy baselines belong to "
            "other users, so RLS hides them from the anon/publishable key.",
            file=sys.stderr,
        )
        return 2

    from supabase import create_client

    db = create_client(url, service_key)
    result = run_backfill(db, apply=args.apply)

    if args.json:
        print(json.dumps(result, indent=2, default=str))
    else:
        _print_report(result, args.apply)

    return 1 if result.get("errors") else 0


if __name__ == "__main__":
    raise SystemExit(main())
