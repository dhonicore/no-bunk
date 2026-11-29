-- NoBunk V2 — Development Seed Data (DEV ONLY / DISPOSABLE DATABASES)
-- Run AFTER 001_initial_schema.sql, ONLY on a disposable development database.
-- Idempotent: uses ON CONFLICT to avoid duplicates on re-run.
--
-- !! NEVER RUN ON PRODUCTION !! This inserts fixed-ID fixture users and a
-- full semester timetable. It is separated from the production migration
-- path and refuses to run unless the caller explicitly opts in. The fixture
-- email uses a reserved `.invalid` domain so seeds cannot claim a real
-- user's identity.

BEGIN;

DO $$
BEGIN
    IF current_setting('nobunk.allow_dev_seed', true) IS DISTINCT FROM 'yes' THEN
        RAISE EXCEPTION
            'REFUSED: 002_dev_seed.sql is DEV ONLY. Set '
            'nobunk.allow_dev_seed = yes only on a disposable database.';
    END IF;
END $$;

-- ── 1. Semester Config ───────────────────────────────────────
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

-- ── 2. Subjects (11 ISE 3rd-semester) ───────────────────────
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

-- ── 3. Test User ────────────────────────────────────────────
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

-- ── 4. Holidays ────────────────────────────────────────────
-- Source: COE_AY_2026-27_Odd_Sem_.pdf (BE-III sem, non-Sunday holidays only)
-- Sundays are already skipped by the engine (weekday < 6).

hols AS (
    INSERT INTO holidays (semester_id, date, name)
    SELECT sem.id, h.date::date, h.name
    FROM sem, (VALUES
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
)

-- ── 5. Events (ISE 3rd-sem relevant) ────────────────────────
INSERT INTO events (semester_id, title, date, category, notes)
SELECT sem.id, e.title, e.date::date, e.category, e.notes
FROM sem, (VALUES
    ('3rd Sem. Orientation – ISE Dept.', '2026-09-18', 'general', ''),
    ('Parents Meet (3rd & 5th Sem.) – ISE, ECE, MBA', '2026-09-26', 'parents_meet', ''),
    ('IAT-1 (BE-I, III, V sem.)', '2026-10-27', 'iat', 'End date: 2026-10-30'),
    ('IAT-2 (BE-I, III, V sem.)', '2026-12-21', 'iat', 'End date: 2026-12-24'),
    ('CX Test (BE-I, III, V Sem.)', '2026-12-26', 'exam', ''),
    ('Dept. Level Mini Project Exhibition – III Sem', '2026-12-09', 'exhibition', '')
) AS e(title, date, category, notes)
ON CONFLICT DO NOTHING;

-- ── 6. Attendance Baselines ──────────────────────────────────
-- Coherent fixture as of 2026-09-14 (audit-verified): conducted equals
-- the attendance-bearing sessions the schedule engine generates for
-- 2026-09-08 → 2026-09-14 per subject (22 total; Mon 14th is a holiday,
-- so Mon-only subjects sit at 0/0). Present <= conducted throughout.
-- Self-contained: the usr/sub/sem names above are CTEs scoped to their
-- own statement and are NOT visible here, so this block resolves the
-- dev user and subjects from the real tables by literal ID instead.
-- Safe to paste and run standalone in the SQL editor.
INSERT INTO attendance_baselines (user_id, subject_id, conducted, present, as_of_date)
SELECT
    'b0000000-0000-0000-0000-000000000001'::uuid,
    s.id,
    b.conducted,
    b.present,
    '2026-09-14'::date
FROM subjects s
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
) AS b(name, conducted, present) ON s.name = b.name
WHERE s.semester_id = 'a0000000-0000-0000-0000-000000000001'::uuid
ON CONFLICT (user_id, subject_id)
DO UPDATE SET
    conducted = EXCLUDED.conducted,
    present   = EXCLUDED.present,
    as_of_date = EXCLUDED.as_of_date;

COMMIT;
