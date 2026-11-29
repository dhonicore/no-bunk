-- NoBunk V2 — Same-day multi-session attendance weight
--
-- The UI groups a subject's sessions on one day into a single markable row
-- (attendance_records is keyed by user+subject+date). Friday Java has two
-- sessions, so one row must count twice; otherwise totals undercount.
-- This column records how many scheduled sessions a mark covers. It is set
-- by the write routes from the schedule engine; existing rows default to 1
-- (their previous meaning).
--
-- Safe to re-run. The whole migration is one transaction.

BEGIN;

ALTER TABLE attendance_records
    ADD COLUMN IF NOT EXISTS session_count INTEGER NOT NULL DEFAULT 1;

ALTER TABLE attendance_records
    DROP CONSTRAINT IF EXISTS attendance_records_session_count_positive;
ALTER TABLE attendance_records
    ADD CONSTRAINT attendance_records_session_count_positive
    CHECK (session_count >= 1) NOT VALID;

-- Historical rows cannot be reconstructed reliably — leave them at 1.

COMMIT;
