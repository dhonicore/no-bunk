-- NoBunk V2 — Per-slot attendance record key (013)
--
-- Same-day double sessions of one subject (Friday Java x2) share a single
-- (user_id, subject_id, date) row today, so only one of them can ever be
-- stored. This migration makes the record key
-- (user_id, subject_id, date, session_index):
--
--   session_index = 0  → day aggregate covering all sessions (current UI
--                        behavior; session_count comes from the engine).
--   session_index >= 1 → a single slot (session_count = 1).
--
-- BACK UP attendance_records BEFORE APPLYING (pg_dump at minimum). The
-- unique-constraint swap below takes a brief ACCESS EXCLUSIVE lock; apply
-- during a maintenance window. Safe to re-run: every step is IF EXISTS /
-- duplicate-tolerant, and the whole migration is a single transaction.
--
-- Run AFTER 012 in Supabase Dashboard → SQL Editor.

BEGIN;

-- 1. Slot discriminator. Existing rows default to 0 (day aggregate), which
--    preserves their current meaning exactly.
ALTER TABLE attendance_records
    ADD COLUMN IF NOT EXISTS session_index INTEGER NOT NULL DEFAULT 0;

-- 2. Bounds: at most 8 markable slots per subject per day (real days have 1-2).
ALTER TABLE attendance_records
    DROP CONSTRAINT IF EXISTS attendance_records_session_index_bounds;
ALTER TABLE attendance_records
    ADD CONSTRAINT attendance_records_session_index_bounds
    CHECK (session_index BETWEEN 0 AND 7) NOT VALID;

-- 3. Swap the unique key from (user, subject, date) to
--    (user, subject, date, session_index). The old inline UNIQUE in 001 was
--    created without an explicit name, so resolve it from the catalog instead
--    of guessing (auto-names vary by Postgres version).
DO $$
DECLARE
    old_name text;
BEGIN
    SELECT c.conname INTO old_name
    FROM pg_constraint c
    JOIN pg_class t ON t.oid = c.conrelid
    JOIN pg_attribute a_user ON a_user.attrelid = t.oid AND a_user.attname = 'user_id'
    JOIN pg_attribute a_subj ON a_subj.attrelid = t.oid AND a_subj.attname = 'subject_id'
    JOIN pg_attribute a_date ON a_date.attrelid = t.oid AND a_date.attname = 'date'
    WHERE t.relname = 'attendance_records'
      AND c.contype = 'u'
      AND c.conkey @> ARRAY[a_user.attnum, a_subj.attnum, a_date.attnum]
      AND NOT (c.conkey @> ARRAY[(
          SELECT attnum FROM pg_attribute
          WHERE attrelid = t.oid AND attname = 'session_index'
      )])
    LIMIT 1;
    IF old_name IS NOT NULL THEN
        EXECUTE format('ALTER TABLE attendance_records DROP CONSTRAINT IF EXISTS %I', old_name);
    END IF;
END $$;

ALTER TABLE attendance_records
    DROP CONSTRAINT IF EXISTS attendance_records_user_subject_date_slot_key;
ALTER TABLE attendance_records
    ADD CONSTRAINT attendance_records_user_subject_date_slot_key
    UNIQUE (user_id, subject_id, date, session_index);

COMMIT;
