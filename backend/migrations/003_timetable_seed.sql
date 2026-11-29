-- NoBunk V2 — CMRIT ISE 3rd-Semester Section A Timetable (DEV ONLY)
-- Run AFTER 002_dev_seed.sql, ONLY on a disposable development database.
-- Idempotent: uses ON CONFLICT to avoid duplicates.
-- Requires the same explicit dev opt-in as 002_dev_seed.sql.
--
-- Actual CMRIT Section A timetable for 3rd Semester ISE.
-- Non-attendance-tracked periods (Project, Music/Yoga, Club Activity, Events) excluded.
--
-- Lab Rotations:
--   Mon 08:00-10:00: A1=PM Lab, A2=DSA Lab, A3=Java Lab
--   Tue 14:00-16:00: A1=DSA Lab, A2=Java Lab, A3=PM Lab
--   Thu 08:00-10:00: A1=Java Lab, A2=PM Lab, A3=DSA Lab

BEGIN;

DO $$
BEGIN
    IF current_setting('nobunk.allow_dev_seed', true) IS DISTINCT FROM 'yes' THEN
        RAISE EXCEPTION
            'REFUSED: 003_timetable_seed.sql is DEV ONLY. Set '
            'nobunk.allow_dev_seed = yes only on a disposable database.';
    END IF;
END $$;

WITH sem AS (
    SELECT id AS semester_id FROM semester_config
    WHERE id = 'a0000000-0000-0000-0000-000000000001'::uuid
),
sub AS (
    SELECT id, name FROM subjects WHERE semester_id = (SELECT semester_id FROM sem)
),

-- ── MONDAY (day_of_week=0) ──────────────────────────────────
-- 08:00-10:00  Lab rotation
-- 10:20-11:20  Math
-- 11:20-12:20  OS
-- 13:00-14:00  TYL Soft Skills
-- 14:00-15:00  Java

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

-- ── TUESDAY (day_of_week=1) ─────────────────────────────────
-- 08:00-09:00  OS
-- 09:00-10:00  Math
-- 10:20-11:20  TYL Technical Training
-- 11:20-12:20  DDCO
-- 13:00-14:00  DSA
-- 14:00-16:00  Lab rotation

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

-- ── WEDNESDAY (day_of_week=2) ───────────────────────────────
-- 08:00-09:00  Math
-- 09:00-10:00  TYL L3
-- 10:20-11:20  DSA
-- 11:20-12:20  DDCO
-- 13:00-14:00  OS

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

-- ── THURSDAY (day_of_week=3) ────────────────────────────────
-- 08:00-10:00  Lab rotation
-- 10:20-11:20  DSA
-- 11:20-12:20  Java
-- 13:00-14:00  DDCO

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

-- ── FRIDAY (day_of_week=4) ──────────────────────────────────
-- 08:00-09:00  Java
-- 09:00-10:00  OS
-- 10:20-11:20  DSA
-- 11:20-12:20  Java
-- 13:00-14:00  TYL Technical Training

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

-- ── SATURDAY (day_of_week=5) ────────────────────────────────
-- 08:00-09:00  Math
-- 09:00-10:00  DDCO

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

-- ── PHASES ──────────────────────────────────────────────────
phases AS (
    INSERT INTO phases (semester_id, name, start_date, end_date, target_pct, is_active)
    SELECT
        (SELECT semester_id FROM sem),
        p.name,
        p.start_date::date,
        p.end_date::date,
        p.target_pct,
        p.is_active
    FROM (VALUES
        ('IAT 1',    '2026-09-08', '2026-09-30', 75, TRUE),
        ('IAT 2',    '2026-10-01', '2026-10-31', 80, FALSE),
        ('End-Sem',  '2026-11-01', '2026-12-31', 85, FALSE)
    ) AS p(name, start_date, end_date, target_pct, is_active)
    ON CONFLICT DO NOTHING
),

-- ── HOLIDAYS ────────────────────────────────────────────────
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

-- ── TIMETABLE OVERRIDES ─────────────────────────────────────
ovrs AS (
    INSERT INTO timetable_overrides (semester_id, override_date, override_type, target_day_of_week, subject_id, notes)
    SELECT (SELECT semester_id FROM sem), o.override_date::date, o.override_type, o.target_day_of_week, o.subject_id::uuid, o.notes
    FROM (VALUES
        ('2026-09-25', 'cancel_subject', NULL, (SELECT id FROM sub WHERE name = 'TYL – Technical Training'), 'TYL Technical Training Friday class cancelled'),
        ('2026-09-29', 'replace_day', 5, NULL, 'Saturday timetable'),
        ('2026-10-06', 'replace_day', 2, NULL, 'Wednesday timetable'),
        ('2026-10-19', 'replace_day', 5, NULL, 'Saturday timetable'),
        ('2026-10-22', 'replace_day', 5, NULL, 'Saturday timetable'),
        ('2026-11-19', 'replace_day', 1, NULL, 'Tuesday timetable'),
        ('2026-11-30', 'replace_day', 1, NULL, 'Tuesday timetable'),
        ('2026-12-09', 'replace_day', 5, NULL, 'Saturday timetable')
    ) AS o(override_date, override_type, target_day_of_week, subject_id, notes)
    ON CONFLICT DO NOTHING
)

SELECT 1;

COMMIT;
