-- NoBunk V2 — Add cancel_subject override type and subject_id column
-- Run AFTER 006_baseline_as_of_date.sql
-- Adds targeted cancellation mechanism for individual subjects on specific dates.

BEGIN;

-- Add cancel_subject to the override_type enum
ALTER TYPE override_type ADD VALUE IF NOT EXISTS 'cancel_subject';

-- Add subject_id column for cancel_subject overrides
ALTER TABLE timetable_overrides
ADD COLUMN IF NOT EXISTS subject_id UUID REFERENCES subjects(id) ON DELETE CASCADE;

COMMENT ON COLUMN timetable_overrides.subject_id IS
'For cancel_subject overrides: the subject to cancel on the override date. Null for other override types.';

COMMIT;
