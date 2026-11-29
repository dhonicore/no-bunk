-- NoBunk V2 — Initial Schema Migration
-- Run against a clean Postgres/Supabase database.
-- This file is fully idempotent: safe to re-run against any state.
-- The whole migration is one transaction.

BEGIN;

-- ──────────────────────────────────────────────────────────
-- 1. SEMESTER CONFIG
-- ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS semester_config (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          TEXT NOT NULL,               -- e.g. "3rd Semester ISE 2025-26"
    start_date    DATE NOT NULL,
    end_date      DATE NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ──────────────────────────────────────────────────────────
-- 2. USERS
-- ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS users (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email             TEXT NOT NULL UNIQUE,
    name              TEXT NOT NULL DEFAULT '',
    section           TEXT NOT NULL DEFAULT 'A',
    batch             TEXT NOT NULL DEFAULT 'A2',
    attendance_target INTEGER NOT NULL DEFAULT 85,  -- percent, user-editable
    onboarded         BOOLEAN NOT NULL DEFAULT FALSE,
    semester_id       UUID REFERENCES semester_config(id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ──────────────────────────────────────────────────────────
-- 3. SUBJECTS
-- ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS subjects (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    code       TEXT,                            -- optional short code e.g. "CS301"
    is_lab     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (semester_id, name)
);

-- Seed the 11 ISE 3rd-semester subjects for a given semester.
-- Call this after inserting semester_config.
-- INSERT INTO subjects (semester_id, name, is_lab) VALUES
--   ('<semester_uuid>', 'DSA',                    FALSE),
--   ('<semester_uuid>', 'DSA Lab',                TRUE),
--   ('<semester_uuid>', 'DDCO',                   FALSE),
--   ('<semester_uuid>', 'Java',                   FALSE),
--   ('<semester_uuid>', 'Java Lab',               TRUE),
--   ('<semester_uuid>', 'OS',                     FALSE),
--   ('<semester_uuid>', 'Math',                   FALSE),
--   ('<semester_uuid>', 'Project Management Lab', TRUE),
--   ('<semester_uuid>', 'TYL L3',                 FALSE),
--   ('<semester_uuid>', 'TYL – Technical Training', FALSE),
--   ('<semester_uuid>', 'TYL – Soft Skills',      FALSE);

-- ──────────────────────────────────────────────────────────
-- 4. ATTENDANCE BASELINES
--    Mid-semester snapshot. One row per (user, subject).
--    No fake historical records — future logs start from this point.
--    as_of_date: the date up to which this baseline covers attendance.
--    Attendance records for dates <= as_of_date are rejected to prevent double-counting.
-- ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS attendance_baselines (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject_id UUID NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    conducted  INTEGER NOT NULL DEFAULT 0,  -- total classes before join
    present    INTEGER NOT NULL DEFAULT 0,  -- classes attended before join
    as_of_date DATE,                        -- baseline covers attendance up to this date (inclusive)
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (user_id, subject_id),
    CHECK (present >= 0),
    CHECK (conducted >= 0),
    CHECK (present <= conducted)
);

-- ──────────────────────────────────────────────────────────
-- 5. ATTENDANCE RECORDS
--    Individual class logs after baseline. One row per (user, subject, date).
-- ──────────────────────────────────────────────────────────
DO $$ BEGIN
    CREATE TYPE attendance_status AS ENUM ('present', 'absent', 'cancelled');
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS attendance_records (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject_id UUID NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    date       DATE NOT NULL,
    status     attendance_status NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (user_id, subject_id, date)
);

CREATE INDEX IF NOT EXISTS idx_attendance_records_user ON attendance_records (user_id);
CREATE INDEX IF NOT EXISTS idx_attendance_records_user_subject ON attendance_records (user_id, subject_id);
CREATE INDEX IF NOT EXISTS idx_attendance_records_date ON attendance_records (date);

-- ──────────────────────────────────────────────────────────
-- 6. PHASES
--    Grading periods with their own target percentages.
--    Changing/switching phases must NOT alter or delete logs.
-- ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS phases (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,                   -- e.g. "IAT 1", "Mid-Sem", "End-Sem"
    start_date  DATE NOT NULL,
    end_date    DATE NOT NULL,
    target_pct  INTEGER NOT NULL DEFAULT 85,     -- target for this phase
    is_active   BOOLEAN NOT NULL DEFAULT FALSE,  -- only one active per semester
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),

    CHECK (end_date >= start_date),
    CHECK (target_pct >= 0 AND target_pct <= 100)
);

-- ──────────────────────────────────────────────────────────
-- 7. TIMETABLE ENTRIES
--    Recurring weekly schedule. Supports batch lab rotations.
-- ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS timetable_entries (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id  UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    section      TEXT NOT NULL,                    -- e.g. "A"
    batch        TEXT,                             -- e.g. "A1", "A2", "A3" (NULL for non-batch)
    day_of_week  SMALLINT NOT NULL,                -- 0=Mon .. 6=Sun
    subject_id   UUID NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    start_time   TIME NOT NULL,
    end_time     TIME NOT NULL,
    room         TEXT NOT NULL DEFAULT '',
    is_lab       BOOLEAN NOT NULL DEFAULT FALSE,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),

    CHECK (day_of_week >= 0 AND day_of_week <= 6),
    CHECK (end_time > start_time)
);

CREATE INDEX IF NOT EXISTS idx_timetable_section ON timetable_entries (semester_id, section, day_of_week);

-- ──────────────────────────────────────────────────────────
-- 8. TIMETABLE OVERRIDES
--    Per-date overrides for the recurring timetable.
--    Allows replacing a day, marking off, cancelling a specific subject, or custom schedule.
-- ──────────────────────────────────────────────────────────
DO $$ BEGIN
    CREATE TYPE override_type AS ENUM ('replace_day', 'custom', 'off', 'cancel_subject');
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS timetable_overrides (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id        UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    override_date      DATE NOT NULL,
    override_type      override_type NOT NULL,
    target_day_of_week SMALLINT,                  -- for replace_day: which recurring day to use
    subject_id         UUID REFERENCES subjects(id) ON DELETE CASCADE,  -- for cancel_subject: which subject to cancel
    notes              TEXT NOT NULL DEFAULT '',
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),

    CHECK (target_day_of_week IS NULL OR (target_day_of_week >= 0 AND target_day_of_week <= 6))
);

-- ──────────────────────────────────────────────────────────
-- 9. EVENTS
--    Informational only. Ignored by attendance engine.
-- ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS events (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    date        DATE NOT NULL,
    category    TEXT NOT NULL DEFAULT 'general',  -- orientation, parents_meet, iat, exhibition, general
    notes       TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- ──────────────────────────────────────────────────────────
-- 10. HOLIDAYS
--     Non-working days. Attendance engine skips these.
-- ──────────────────────────────────────────────────────────
CREATE TABLE IF NOT EXISTS holidays (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    date        DATE NOT NULL,
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),

    UNIQUE (semester_id, date)
);

-- ──────────────────────────────────────────────────────────
-- ROW-LEVEL SECURITY (Supabase)
-- Enable RLS on all tables. Policies are added per Supabase project.
-- ──────────────────────────────────────────────────────────
ALTER TABLE semester_config      ENABLE ROW LEVEL SECURITY;
ALTER TABLE users                ENABLE ROW LEVEL SECURITY;
ALTER TABLE subjects             ENABLE ROW LEVEL SECURITY;
ALTER TABLE attendance_baselines ENABLE ROW LEVEL SECURITY;
ALTER TABLE attendance_records   ENABLE ROW LEVEL SECURITY;
ALTER TABLE phases               ENABLE ROW LEVEL SECURITY;
ALTER TABLE timetable_entries    ENABLE ROW LEVEL SECURITY;
ALTER TABLE timetable_overrides  ENABLE ROW LEVEL SECURITY;
ALTER TABLE events               ENABLE ROW LEVEL SECURITY;
ALTER TABLE holidays             ENABLE ROW LEVEL SECURITY;

-- ──────────────────────────────────────────────────────────
-- UPDATED_AT TRIGGER
-- ──────────────────────────────────────────────────────────
CREATE OR REPLACE FUNCTION update_updated_at()
RETURNS TRIGGER AS $$
BEGIN
    NEW.updated_at = now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DO $$ BEGIN
    CREATE TRIGGER trg_users_updated_at
        BEFORE UPDATE ON users
        FOR EACH ROW EXECUTE FUNCTION update_updated_at();
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TRIGGER trg_attendance_baselines_updated_at
        BEFORE UPDATE ON attendance_baselines
        FOR EACH ROW EXECUTE FUNCTION update_updated_at();
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

DO $$ BEGIN
    CREATE TRIGGER trg_semester_config_updated_at
        BEFORE UPDATE ON semester_config
        FOR EACH ROW EXECUTE FUNCTION update_updated_at();
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

COMMIT;
