-- NoBunk V2 — Full Database Reset
-- Paste this into Supabase Dashboard → SQL Editor → Run
--
-- What this does:
--   1. Drops all 6 V1 NoBunk tables (if they exist)
--   2. Creates all 10 V2 tables + enums + indexes + triggers
--   3. Seeds semester, 11 subjects, test user + baselines
--   4. Seeds timetable, phases, holidays, overrides
--
-- !! DESTRUCTIVE — DESTROYS ALL USER DATA !!
-- The "V1 tables" dropped below are also the real V2 table names. This
-- script drops them with CASCADE, wiping every user's baselines and
-- attendance records, then recreates a STALE schema with RLS enabled and
-- ZERO policies (a total outage). Never run it on a project with real users.
--
-- REFUSED BY DEFAULT: wrapped in a single transaction that aborts unless the
-- caller explicitly opts in with:
--   SET nobunk.allow_full_reset = 'I_DESTROY_DATA';
-- Take a verified backup before opting in.

BEGIN;

DO $$
BEGIN
    IF current_setting('nobunk.allow_full_reset', true) IS DISTINCT FROM 'I_DESTROY_DATA' THEN
        RAISE EXCEPTION
            'REFUSED: 000_full_reset.sql deletes all NoBunk data and leaves '
            'RLS with no policies. This is for disposable dev databases only.';
    END IF;
END $$;

-- ══════════════════════════════════════════════════════════════
-- STEP 1: DROP V1 TABLES
-- ══════════════════════════════════════════════════════════════

DROP TABLE IF EXISTS attendance_records CASCADE;
DROP TABLE IF EXISTS timetable CASCADE;
DROP TABLE IF EXISTS subjects CASCADE;
DROP TABLE IF EXISTS holidays CASCADE;
DROP TABLE IF EXISTS semester_config CASCADE;
DROP TABLE IF EXISTS users CASCADE;

-- ══════════════════════════════════════════════════════════════
-- STEP 2: CREATE V2 SCHEMA (from 001_initial_schema.sql)
-- ══════════════════════════════════════════════════════════════

CREATE TABLE IF NOT EXISTS semester_config (
    id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    name          TEXT NOT NULL,
    start_date    DATE NOT NULL,
    end_date      DATE NOT NULL,
    created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS users (
    id                UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    email             TEXT NOT NULL UNIQUE,
    name              TEXT NOT NULL DEFAULT '',
    section           TEXT NOT NULL DEFAULT 'A',
    batch             TEXT NOT NULL DEFAULT 'A2',
    attendance_target INTEGER NOT NULL DEFAULT 85,
    onboarded         BOOLEAN NOT NULL DEFAULT FALSE,
    semester_id       UUID REFERENCES semester_config(id) ON DELETE SET NULL,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS subjects (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    name       TEXT NOT NULL,
    code       TEXT,
    is_lab     BOOLEAN NOT NULL DEFAULT FALSE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (semester_id, name)
);

CREATE TABLE IF NOT EXISTS attendance_baselines (
    id         UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    user_id    UUID NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    subject_id UUID NOT NULL REFERENCES subjects(id) ON DELETE CASCADE,
    conducted  INTEGER NOT NULL DEFAULT 0,
    present    INTEGER NOT NULL DEFAULT 0,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (user_id, subject_id),
    CHECK (present >= 0),
    CHECK (conducted >= 0),
    CHECK (present <= conducted)
);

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

CREATE TABLE IF NOT EXISTS phases (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    start_date  DATE NOT NULL,
    end_date    DATE NOT NULL,
    target_pct  INTEGER NOT NULL DEFAULT 85,
    is_active   BOOLEAN NOT NULL DEFAULT FALSE,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (end_date >= start_date),
    CHECK (target_pct >= 0 AND target_pct <= 100)
);

CREATE TABLE IF NOT EXISTS timetable_entries (
    id           UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id  UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    section      TEXT NOT NULL,
    batch        TEXT,
    day_of_week  SMALLINT NOT NULL,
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

DO $$ BEGIN
    CREATE TYPE override_type AS ENUM ('replace_day', 'custom', 'off');
EXCEPTION
    WHEN duplicate_object THEN NULL;
END $$;

CREATE TABLE IF NOT EXISTS timetable_overrides (
    id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id        UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    override_date      DATE NOT NULL,
    override_type      override_type NOT NULL,
    target_day_of_week SMALLINT,
    notes              TEXT NOT NULL DEFAULT '',
    created_at         TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (target_day_of_week IS NULL OR (target_day_of_week >= 0 AND target_day_of_week <= 6))
);

CREATE TABLE IF NOT EXISTS events (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    title       TEXT NOT NULL,
    date        DATE NOT NULL,
    category    TEXT NOT NULL DEFAULT 'general',
    notes       TEXT NOT NULL DEFAULT '',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS holidays (
    id          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
    semester_id UUID NOT NULL REFERENCES semester_config(id) ON DELETE CASCADE,
    date        DATE NOT NULL,
    name        TEXT NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (semester_id, date)
);

-- RLS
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

-- Updated_at trigger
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

-- ══════════════════════════════════════════════════════════════
-- STEP 3: DEV SEED (from 002_dev_seed.sql)
-- ══════════════════════════════════════════════════════════════

WITH sem AS (
    INSERT INTO semester_config (id, name, start_date, end_date)
    VALUES (
        'a0000000-0000-0000-0000-000000000001'::uuid,
        '3rd Semester ISE 2026-27',
        '2026-09-08',
        '2026-12-31'
    )
    ON CONFLICT (id) DO UPDATE SET name = EXCLUDED.name
    RETURNING id
),
sub AS (
    INSERT INTO subjects (semester_id, name, is_lab)
    SELECT sem.id, s.name, s.is_lab
    FROM sem, (VALUES
        ('DSA',                    FALSE),
        ('DSA Lab',                TRUE),
        ('DDCO',                   FALSE),
        ('Java',                   FALSE),
        ('Java Lab',               TRUE),
        ('OS',                     FALSE),
        ('Math',                   FALSE),
        ('Project Management Lab', TRUE),
        ('TYL L3',                 FALSE),
        ('TYL – Technical Training', FALSE),
        ('TYL – Soft Skills',      FALSE)
    ) AS s(name, is_lab)
    ON CONFLICT (semester_id, name) DO UPDATE SET name = EXCLUDED.name
    RETURNING id, name
),
usr AS (
    INSERT INTO users (id, email, name, section, batch, attendance_target, onboarded, semester_id)
    VALUES (
        'b0000000-0000-0000-0000-000000000001'::uuid,
        'dev-user-b0000000@placeholder.invalid',
        'Dhoni',
        'A',
        'A2',
        85,
        TRUE,
        (SELECT id FROM sem)
    )
    ON CONFLICT (id) DO UPDATE SET
        name = EXCLUDED.name,
        semester_id = EXCLUDED.semester_id
    RETURNING id
)
-- Coherent fixture as of 2026-09-14 (audit-verified, mirrors 002_dev_seed.sql):
-- conducted equals the sessions the schedule engine generates for
-- 2026-09-08 → 2026-09-14 per subject (22 total). Present <= conducted.
INSERT INTO attendance_baselines (user_id, subject_id, conducted, present)
SELECT
    usr.id,
    sub.id,
    b.conducted,
    b.present
FROM usr, sub
JOIN (
    VALUES
        ('DSA',                    4, 3),
        ('DSA Lab',                0, 0),
        ('DDCO',                   4, 4),
        ('Java',                   3, 3),
        ('Java Lab',               1, 1),
        ('OS',                     3, 2),
        ('Math',                   3, 3),
        ('Project Management Lab', 1, 1),
        ('TYL L3',                 1, 0),
        ('TYL – Technical Training', 2, 2),
        ('TYL – Soft Skills',      0, 0)
) AS b(name, conducted, present) ON sub.name = b.name
ON CONFLICT (user_id, subject_id)
DO UPDATE SET
    conducted = EXCLUDED.conducted,
    present   = EXCLUDED.present;

-- ══════════════════════════════════════════════════════════════
-- STEP 3b: EVENTS (ISE 3rd-sem relevant, from source doc)
-- ══════════════════════════════════════════════════════════════

INSERT INTO events (semester_id, title, date, category, notes)
SELECT
    'a0000000-0000-0000-0000-000000000001'::uuid,
    e.title, e.date::date, e.category, e.notes
FROM (VALUES
    ('3rd Sem. Orientation – ISE Dept.', '2026-09-18', 'general', ''),
    ('Parents Meet (3rd & 5th Sem.) – ISE, ECE, MBA', '2026-09-26', 'parents_meet', ''),
    ('IAT-1 (BE-I, III, V sem.)', '2026-10-27', 'iat', 'End date: 2026-10-30'),
    ('IAT-2 (BE-I, III, V sem.)', '2026-12-21', 'iat', 'End date: 2026-12-24'),
    ('CX Test (BE-I, III, V Sem.)', '2026-12-26', 'exam', ''),
    ('Dept. Level Mini Project Exhibition – III Sem', '2026-12-09', 'exhibition', '')
) AS e(title, date, category, notes)
ON CONFLICT DO NOTHING;

-- ══════════════════════════════════════════════════════════════
-- STEP 4: TIMETABLE + PHASES + HOLIDAYS (from 003_timetable_seed.sql)
-- ══════════════════════════════════════════════════════════════

WITH sem AS (
    SELECT id AS semester_id FROM semester_config
    WHERE id = 'a0000000-0000-0000-0000-000000000001'::uuid
),
sub AS (
    SELECT id, name FROM subjects WHERE semester_id = (SELECT semester_id FROM sem)
),

-- MONDAY (day_of_week=0)
mon AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', NULL, 0, s.id, t.start_time::time, t.end_time::time, t.room, FALSE
    FROM (VALUES
        ('10:20', '11:20', 'Room 301', 'Math'),
        ('11:20', '12:20', 'Room 301', 'OS'),
        ('13:00', '14:00', 'Room 301', 'TYL – Soft Skills'),
        ('14:00', '15:00', 'Room 301', 'Java')
    ) AS t(start_time, end_time, room, subject_name)
    JOIN sub s ON s.name = t.subject_name
    ON CONFLICT DO NOTHING
),
mon_a1_lab AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', 'A1', 0, s.id, '08:00'::time, '10:00'::time, 'Lab 101', TRUE
    FROM sub s WHERE s.name = 'Project Management Lab'
    ON CONFLICT DO NOTHING
),
mon_a2_lab AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', 'A2', 0, s.id, '08:00'::time, '10:00'::time, 'Lab 102', TRUE
    FROM sub s WHERE s.name = 'DSA Lab'
    ON CONFLICT DO NOTHING
),
mon_a3_lab AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', 'A3', 0, s.id, '08:00'::time, '10:00'::time, 'Lab 103', TRUE
    FROM sub s WHERE s.name = 'Java Lab'
    ON CONFLICT DO NOTHING
),

-- TUESDAY (day_of_week=1)
tue AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', NULL, 1, s.id, t.start_time::time, t.end_time::time, t.room, FALSE
    FROM (VALUES
        ('08:00', '09:00', 'Room 301', 'OS'),
        ('09:00', '10:00', 'Room 301', 'Math'),
        ('10:20', '11:20', 'Room 301', 'TYL – Technical Training'),
        ('11:20', '12:20', 'Room 301', 'DDCO'),
        ('13:00', '14:00', 'Room 301', 'DSA')
    ) AS t(start_time, end_time, room, subject_name)
    JOIN sub s ON s.name = t.subject_name
    ON CONFLICT DO NOTHING
),
tue_a1_lab AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', 'A1', 1, s.id, '14:00'::time, '16:00'::time, 'Lab 101', TRUE
    FROM sub s WHERE s.name = 'DSA Lab'
    ON CONFLICT DO NOTHING
),
tue_a2_lab AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', 'A2', 1, s.id, '14:00'::time, '16:00'::time, 'Lab 102', TRUE
    FROM sub s WHERE s.name = 'Java Lab'
    ON CONFLICT DO NOTHING
),
tue_a3_lab AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', 'A3', 1, s.id, '14:00'::time, '16:00'::time, 'Lab 103', TRUE
    FROM sub s WHERE s.name = 'Project Management Lab'
    ON CONFLICT DO NOTHING
),

-- WEDNESDAY (day_of_week=2)
wed AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', NULL, 2, s.id, t.start_time::time, t.end_time::time, t.room, FALSE
    FROM (VALUES
        ('08:00', '09:00', 'Room 301', 'Math'),
        ('09:00', '10:00', 'Room 301', 'TYL L3'),
        ('10:20', '11:20', 'Room 301', 'DSA'),
        ('11:20', '12:20', 'Room 301', 'DDCO'),
        ('13:00', '14:00', 'Room 301', 'OS')
    ) AS t(start_time, end_time, room, subject_name)
    JOIN sub s ON s.name = t.subject_name
    ON CONFLICT DO NOTHING
),

-- THURSDAY (day_of_week=3)
thu AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', NULL, 3, s.id, t.start_time::time, t.end_time::time, t.room, FALSE
    FROM (VALUES
        ('10:20', '11:20', 'Room 301', 'DSA'),
        ('11:20', '12:20', 'Room 301', 'Java'),
        ('13:00', '14:00', 'Room 301', 'DDCO')
    ) AS t(start_time, end_time, room, subject_name)
    JOIN sub s ON s.name = t.subject_name
    ON CONFLICT DO NOTHING
),
thu_a1_lab AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', 'A1', 3, s.id, '08:00'::time, '10:00'::time, 'Lab 101', TRUE
    FROM sub s WHERE s.name = 'Java Lab'
    ON CONFLICT DO NOTHING
),
thu_a2_lab AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', 'A2', 3, s.id, '08:00'::time, '10:00'::time, 'Lab 102', TRUE
    FROM sub s WHERE s.name = 'Project Management Lab'
    ON CONFLICT DO NOTHING
),
thu_a3_lab AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', 'A3', 3, s.id, '08:00'::time, '10:00'::time, 'Lab 103', TRUE
    FROM sub s WHERE s.name = 'DSA Lab'
    ON CONFLICT DO NOTHING
),

-- FRIDAY (day_of_week=4)
fri AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', NULL, 4, s.id, t.start_time::time, t.end_time::time, t.room, FALSE
    FROM (VALUES
        ('08:00', '09:00', 'Room 301', 'Java'),
        ('09:00', '10:00', 'Room 301', 'OS'),
        ('10:20', '11:20', 'Room 301', 'DSA'),
        ('11:20', '12:20', 'Room 301', 'Java'),
        ('13:00', '14:00', 'Room 301', 'TYL – Technical Training')
    ) AS t(start_time, end_time, room, subject_name)
    JOIN sub s ON s.name = t.subject_name
    ON CONFLICT DO NOTHING
),

-- SATURDAY (day_of_week=5)
sat AS (
    INSERT INTO timetable_entries (semester_id, section, batch, day_of_week, subject_id, start_time, end_time, room, is_lab)
    SELECT (SELECT semester_id FROM sem), 'A', NULL, 5, s.id, t.start_time::time, t.end_time::time, t.room, FALSE
    FROM (VALUES
        ('08:00', '09:00', 'Room 301', 'Math'),
        ('09:00', '10:00', 'Room 301', 'DDCO')
    ) AS t(start_time, end_time, room, subject_name)
    JOIN sub s ON s.name = t.subject_name
    ON CONFLICT DO NOTHING
),

-- PHASES
phases AS (
    INSERT INTO phases (semester_id, name, start_date, end_date, target_pct, is_active)
    SELECT
        (SELECT semester_id FROM sem), p.name,
        p.start_date::date, p.end_date::date, p.target_pct, p.is_active
    FROM (VALUES
        ('IAT 1',    '2026-09-08', '2026-09-30', 75, TRUE),
        ('IAT 2',    '2026-10-01', '2026-10-31', 80, FALSE),
        ('End-Sem',  '2026-11-01', '2026-12-31', 85, FALSE)
    ) AS p(name, start_date, end_date, target_pct, is_active)
    ON CONFLICT DO NOTHING
),

-- HOLIDAYS
-- Source: COE_AY_2026-27_Odd_Sem_.pdf (BE-III sem, non-Sunday holidays only)
hols AS (
    INSERT INTO holidays (semester_id, date, name)
    SELECT (SELECT semester_id FROM sem), h.date::date, h.name
    FROM (VALUES
        ('2026-09-14', 'Varasiddhi Vinayaka Chaturthi'),
        ('2026-09-19', 'Holiday'),
        ('2026-10-02', 'Gandhi Jayanti'),
        ('2026-10-03', 'Holiday'),
        ('2026-10-10', 'Mahalaya Amavasye'),
        ('2026-10-17', 'Holiday'),
        ('2026-10-20', 'Mahanavami/Ayudha Pooja, Vijayadashami'),
        ('2026-10-21', 'Vijayadashami'),
        ('2026-10-31', 'Holiday'),
        ('2026-11-01', 'Kannada Rajyotsava'),
        ('2026-11-07', 'Holiday'),
        ('2026-11-10', 'Balipadyami/Deepavali'),
        ('2026-11-21', 'Holiday'),
        ('2026-11-27', 'Kanakadasa Jayanthi'),
        ('2026-12-05', 'Holiday'),
        ('2026-12-19', 'Holiday'),
        ('2026-12-25', 'Christmas')
    ) AS h(date, name)
    ON CONFLICT DO NOTHING
),

-- TIMETABLE OVERRIDES
ovrs AS (
    INSERT INTO timetable_overrides (semester_id, override_date, override_type, target_day_of_week, notes)
    SELECT (SELECT semester_id FROM sem), o.override_date::date, o.override_type, o.target_day_of_week, o.notes
    FROM (VALUES
        ('2026-09-29', 'replace_day', 5, 'Saturday timetable'),
        ('2026-10-06', 'replace_day', 2, 'Wednesday timetable'),
        ('2026-10-19', 'replace_day', 5, 'Saturday timetable'),
        ('2026-10-22', 'replace_day', 5, 'Saturday timetable'),
        ('2026-11-19', 'replace_day', 1, 'Tuesday timetable'),
        ('2026-11-30', 'replace_day', 1, 'Tuesday timetable'),
        ('2026-12-09', 'replace_day', 5, 'Saturday timetable')
    ) AS o(override_date, override_type, target_day_of_week, notes)
    ON CONFLICT DO NOTHING
)

SELECT 1;

COMMIT;
