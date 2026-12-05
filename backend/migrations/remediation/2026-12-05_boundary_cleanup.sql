-- NoBunk — one-off boundary cleanup for migrations 013/014
-- Date: 2026-12-05
--
-- This is NOT a numbered production migration. It is a narrowly scoped,
-- transactional, idempotent remediation for the two production data issues
-- found by the 014 audit:
--
--   1. 21 aggregate records created AFTER their baseline, on dates already
--      fully covered by that baseline (baseline conducted equals the
--      scheduled count through as_of_date). They are duplicate data and are
--      already excluded from every total by the baseline cutoff.
--   2. 4 active aggregate Java records whose session_count is 1 while the
--      schedule has 2 sessions. Correcting them aligns the stored weight with
--      the current engine semantics.
--
-- Preconditions are asserted before any write. If the production data has
-- changed, the transaction aborts. Re-running after a successful run is a
-- no-op.
--
-- Run ONLY after 013 and 014 are applied, with a verified backup retained.
-- The archive lives in the non-public `remediation` schema and is not exposed
-- through PostgREST.

BEGIN;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';

CREATE SCHEMA IF NOT EXISTS remediation;
REVOKE ALL ON SCHEMA remediation FROM PUBLIC, anon, authenticated;

CREATE TABLE IF NOT EXISTS remediation.attendance_records_archive_20261205 (
    record_id       UUID PRIMARY KEY,
    user_id         UUID NOT NULL,
    subject_id      UUID NOT NULL,
    date            DATE NOT NULL,
    status          public.attendance_status NOT NULL,
    session_count   INTEGER NOT NULL,
    session_index   INTEGER NOT NULL,
    created_at      TIMESTAMPTZ NOT NULL,
    archived_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
    reason          TEXT NOT NULL
);
REVOKE ALL ON remediation.attendance_records_archive_20261205
    FROM PUBLIC, anon, authenticated;

CREATE TABLE IF NOT EXISTS remediation.attendance_session_count_corrections_20261205 (
    record_id       UUID PRIMARY KEY,
    old_session_count INTEGER NOT NULL,
    new_session_count INTEGER NOT NULL,
    corrected_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);
REVOKE ALL ON remediation.attendance_session_count_corrections_20261205
    FROM PUBLIC, anon, authenticated;

-- Exact candidates: aggregate rows created after the baseline, on a date the
-- baseline fully covers, where the baseline conducted equals the schedule
-- through the cutoff. This is the evidence that the record is a duplicate.
CREATE TEMP TABLE covered_candidates ON COMMIT DROP AS
SELECT r.id, r.user_id, r.subject_id, r.date, r.status,
       r.session_count, r.session_index, r.created_at
FROM attendance_records r
JOIN attendance_baselines b
  ON b.user_id = r.user_id AND b.subject_id = r.subject_id
WHERE b.as_of_date IS NOT NULL
  AND r.date <= b.as_of_date
  AND COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
  AND r.status IN ('present', 'absent')
  AND r.created_at > b.created_at
  AND b.conducted = public.nobunk_scheduled_count_through(
      b.user_id, b.subject_id, b.as_of_date
  );

-- Active mismatches: aggregate rows outside the baseline window whose stored
-- weight disagrees with the schedule. Covered rows are handled by deletion.
CREATE TEMP TABLE active_mismatches ON COMMIT DROP AS
SELECT r.id, r.user_id, r.subject_id, r.date,
       r.session_count AS old_session_count,
       public.nobunk_session_count(r.user_id, r.subject_id, r.date) AS new_session_count
FROM attendance_records r
LEFT JOIN attendance_baselines b
  ON b.user_id = r.user_id AND b.subject_id = r.subject_id
WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
  AND r.session_count <> public.nobunk_session_count(
      r.user_id, r.subject_id, r.date
  )
  AND NOT (
      (b.as_of_date IS NOT NULL AND r.date <= b.as_of_date)
      OR (b.as_of_date IS NULL AND b.created_at IS NOT NULL
          AND r.date < (b.created_at AT TIME ZONE 'Asia/Kolkata')::date)
      OR (b.as_of_date IS NULL AND b.created_at IS NULL)
  );

DO $$
DECLARE
    covered_count integer;
    active_count integer;
BEGIN
    SELECT count(*) INTO covered_count FROM covered_candidates;
    SELECT count(*) INTO active_count FROM active_mismatches;

    IF covered_count = 0 AND active_count = 0 THEN
        RAISE NOTICE 'boundary cleanup already applied; nothing to do';
        RETURN;
    END IF;

    IF covered_count <> 21 OR active_count <> 4 THEN
        RAISE EXCEPTION
            'boundary cleanup precondition failed: covered=%, active=% (expected 21 and 4)',
            covered_count, active_count;
    END IF;
END $$;

INSERT INTO remediation.attendance_records_archive_20261205
    (record_id, user_id, subject_id, date, status, session_count,
     session_index, created_at, reason)
SELECT c.id, c.user_id, c.subject_id, c.date, c.status, c.session_count,
       c.session_index, c.created_at, 'baseline_covered_duplicate_20261205'
FROM covered_candidates c
ON CONFLICT (record_id) DO NOTHING;

DELETE FROM attendance_records r
USING covered_candidates c
WHERE r.id = c.id;

INSERT INTO remediation.attendance_session_count_corrections_20261205
    (record_id, old_session_count, new_session_count)
SELECT id, old_session_count, new_session_count
FROM active_mismatches
ON CONFLICT (record_id) DO NOTHING;

UPDATE attendance_records r
SET session_count = m.new_session_count
FROM active_mismatches m
WHERE r.id = m.id;

DO $$
DECLARE
    remaining_covered integer;
    remaining_active integer;
BEGIN
    SELECT count(*) INTO remaining_covered
    FROM attendance_records r
    JOIN attendance_baselines b
      ON b.user_id = r.user_id AND b.subject_id = r.subject_id
    WHERE b.as_of_date IS NOT NULL
      AND r.date <= b.as_of_date
      AND COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
      AND r.status IN ('present', 'absent')
      AND r.created_at > b.created_at
      AND b.conducted = public.nobunk_scheduled_count_through(
          b.user_id, b.subject_id, b.as_of_date
      );

    SELECT count(*) INTO remaining_active
    FROM attendance_records r
    LEFT JOIN attendance_baselines b
      ON b.user_id = r.user_id AND b.subject_id = r.subject_id
    WHERE COALESCE((to_jsonb(r) ->> 'session_index')::int, 0) = 0
      AND r.session_count <> public.nobunk_session_count(
          r.user_id, r.subject_id, r.date
      )
      AND NOT (
          (b.as_of_date IS NOT NULL AND r.date <= b.as_of_date)
          OR (b.as_of_date IS NULL AND b.created_at IS NOT NULL
              AND r.date < (b.created_at AT TIME ZONE 'Asia/Kolkata')::date)
          OR (b.as_of_date IS NULL AND b.created_at IS NULL)
      );

    IF remaining_covered <> 0 OR remaining_active <> 0 THEN
        RAISE EXCEPTION
            'boundary cleanup verification failed: covered=%, active=%',
            remaining_covered, remaining_active;
    END IF;
END $$;

COMMIT;
