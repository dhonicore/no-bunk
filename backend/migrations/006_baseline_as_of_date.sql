-- NoBunk V2 — Add as_of_date to attendance_baselines
-- Run AFTER 005_rls_production.sql
-- Adds baseline coverage tracking to prevent double-counting with History records.

BEGIN;

-- Add as_of_date column to track up to which date the baseline covers attendance
ALTER TABLE attendance_baselines
ADD COLUMN IF NOT EXISTS as_of_date DATE;

COMMENT ON COLUMN attendance_baselines.as_of_date IS
'Baseline covers attendance up to this date (inclusive). Attendance records for dates <= as_of_date are rejected to prevent double-counting with History records.';

COMMIT;
