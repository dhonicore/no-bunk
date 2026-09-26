-- NoBunk V2 — Legacy baseline as_of_date review queue
-- Run AFTER 006_baseline_as_of_date.sql (and 007).
--
-- Migration 006 added attendance_baselines.as_of_date but did not rewrite rows
-- created before it (as_of_date IS NULL). Those rows are ambiguous data: the
-- dashboard cannot apply the cutoff invariant (record.date > as_of_date) to
-- them, so pre-onboarding attendance keeps being counted twice.
--
-- This table is the OUTPUT of the backfill classification, never a guess:
--   backend/scripts/backfill_baseline_as_of.py   (dry-run first)
--   backend/app/services/baseline_backfill.py    (resolve_backfill_cutoff)
-- A baseline row lands here ONLY when no unique session day reproduces its
-- per-subject conducted counts — a human must decide its cutoff.
--
-- Nothing else in the app reads this table; it exists so production SQL can
-- be audited before/as_of_date is applied, and so no other migration (or
-- code path) has to decide a cutoff on its own.
--
-- Table only: no INSERT/UPDATE/SELECT policies are granted. Service-role
-- access only (the backfill script), consistent with other admin tables.

BEGIN;

CREATE TABLE IF NOT EXISTS baseline_as_of_review (
    baseline_id         UUID PRIMARY KEY REFERENCES attendance_baselines(id) ON DELETE CASCADE,
    user_id             UUID REFERENCES users(id) ON DELETE CASCADE,
    subject_id          UUID REFERENCES subjects(id) ON DELETE SET NULL,
    reason              TEXT NOT NULL,
    baseline_created_at TIMESTAMPTZ,
    conducted           INTEGER,
    -- Set by whoever resolves the row manually (the only "resolution" path).
    resolved_as_of_date DATE,
    resolved_note       TEXT,
    resolved_at         TIMESTAMPTZ,
    created_at          TIMESTAMPTZ NOT NULL DEFAULT now()
);

COMMENT ON TABLE baseline_as_of_review IS
'Legacy attendance_baselines rows (as_of_date IS NULL) whose cutoff could not be derived deterministically. Backfill writes here instead of guessing; a human fills resolved_as_of_date.';

ALTER TABLE baseline_as_of_review ENABLE ROW LEVEL SECURITY;

COMMIT;
