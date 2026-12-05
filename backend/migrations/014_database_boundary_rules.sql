-- NoBunk V2 — Database-boundary business rules (014)
--
-- Run AFTER 012. It is pre-013 compatible and may be applied before or after
-- 013: the attendance trigger reads session_index from the row JSON and treats
-- a missing column as the aggregate path. This migration closes the direct-
-- PostgREST bypass: a client holding the publishable key and a valid user JWT
-- can reach PostgREST directly, so RLS alone is not enough to enforce
-- attendance rules. The triggers below mirror the FastAPI write path at the
-- database boundary:
--
--   * attendance_records: date must be a real scheduled session for the
--     user's section/batch, not a holiday/blackout, not covered by the
--     subject baseline; session_count must match the schedule; per-slot rows
--     cover exactly one session; "cancelled" is server-managed only.
--   * attendance_baselines: cutoff cannot be in the future, conducted cannot
--     exceed the scheduled sessions through the cutoff, and the cutoff cannot
--     cover existing records.
--   * users: target is one of 75/80/85; cohort must exist in the timetable;
--     onboarded can only become true when a baseline exists.
--
-- The FastAPI path keeps using the user-scoped JWT and the existing table
-- grants. No service-role key is introduced. SECURITY DEFINER functions pin
-- an empty search_path and are not executable by public roles.
--
-- Safe to re-run: every object is CREATE OR REPLACE / DROP IF EXISTS.
-- The whole migration is one transaction.

BEGIN;

-- ── Helpers ──────────────────────────────────────────────────────────

CREATE OR REPLACE FUNCTION public.nobunk_local_today()
RETURNS date
LANGUAGE sql
STABLE
SET search_path = ''
AS $$
    SELECT (now() AT TIME ZONE 'Asia/Kolkata')::date
$$;

CREATE OR REPLACE FUNCTION public.nobunk_event_end_date(p_notes text)
RETURNS date
LANGUAGE plpgsql
IMMUTABLE
SET search_path = ''
AS $$
DECLARE
    v_token text;
BEGIN
    IF p_notes IS NULL OR position('End date:' in p_notes) = 0 THEN
        RETURN NULL;
    END IF;
    v_token := split_part(split_part(p_notes, 'End date:', 2), ' ', 1);
    IF v_token = '' THEN
        RETURN NULL;
    END IF;
    RETURN v_token::date;
EXCEPTION WHEN others THEN
    RETURN NULL;
END;
$$;

CREATE OR REPLACE FUNCTION public.nobunk_effective_dow(
    p_semester_id uuid,
    p_date date
)
RETURNS smallint
LANGUAGE sql
STABLE
SET search_path = ''
AS $$
    SELECT CASE
        WHEN EXISTS (
            SELECT 1 FROM public.timetable_overrides o
            WHERE o.semester_id = p_semester_id
              AND o.override_date = p_date
              AND o.override_type = 'off'
        ) THEN NULL
        ELSE COALESCE(
            (
                SELECT o.target_day_of_week
                FROM public.timetable_overrides o
                WHERE o.semester_id = p_semester_id
                  AND o.override_date = p_date
                  AND o.override_type = 'replace_day'
                  AND o.target_day_of_week IS NOT NULL
                ORDER BY o.created_at, o.id
                LIMIT 1
            ),
            (EXTRACT(ISODOW FROM p_date)::smallint - 1)
        )
    END
$$;

CREATE OR REPLACE FUNCTION public.nobunk_is_blackout(
    p_semester_id uuid,
    p_date date
)
RETURNS boolean
LANGUAGE sql
STABLE
SET search_path = ''
AS $$
    SELECT EXISTS (
        SELECT 1
        FROM public.events e
        WHERE e.semester_id = p_semester_id
          AND e.category IN ('iat', 'exam', 'exhibition')
          AND (
              e.date = p_date
              OR (
                  e.category = 'iat'
                  AND p_date BETWEEN e.date
                      AND COALESCE(public.nobunk_event_end_date(e.notes), e.date)
              )
          )
    )
$$;

-- Number of attendance-bearing sessions for one subject on one date for the
-- user's stored cohort. Mirrors app.services.attendance.resolve_today_schedule:
-- blackout -> holiday -> off -> replace_day -> recurring entries -> cancel_subject.
CREATE OR REPLACE FUNCTION public.nobunk_session_count(
    p_user_id uuid,
    p_subject_id uuid,
    p_date date
)
RETURNS integer
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_user public.users%ROWTYPE;
    v_sem public.semester_config%ROWTYPE;
    v_dow smallint;
    v_count integer;
BEGIN
    SELECT * INTO v_user FROM public.users WHERE id = p_user_id;
    IF NOT FOUND OR v_user.semester_id IS NULL THEN
        RETURN 0;
    END IF;

    SELECT * INTO v_sem FROM public.semester_config WHERE id = v_user.semester_id;
    IF NOT FOUND OR p_date < v_sem.start_date OR p_date > v_sem.end_date THEN
        RETURN 0;
    END IF;

    IF EXISTS (
        SELECT 1 FROM public.holidays h
        WHERE h.semester_id = v_user.semester_id AND h.date = p_date
    ) THEN
        RETURN 0;
    END IF;

    IF public.nobunk_is_blackout(v_user.semester_id, p_date) THEN
        RETURN 0;
    END IF;

    v_dow := public.nobunk_effective_dow(v_user.semester_id, p_date);
    IF v_dow IS NULL THEN
        RETURN 0;
    END IF;

    SELECT count(*) INTO v_count
    FROM public.timetable_entries te
    WHERE te.semester_id = v_user.semester_id
      AND te.section = v_user.section
      AND te.day_of_week = v_dow
      AND te.subject_id = p_subject_id
      AND (te.batch IS NULL OR te.batch = v_user.batch)
      AND NOT EXISTS (
          SELECT 1 FROM public.timetable_overrides o
          WHERE o.semester_id = v_user.semester_id
            AND o.override_date = p_date
            AND o.override_type = 'cancel_subject'
            AND o.subject_id = p_subject_id
      );

    RETURN COALESCE(v_count, 0);
END;
$$;

-- Total sessions for one subject from semester start through p_through.
CREATE OR REPLACE FUNCTION public.nobunk_scheduled_count_through(
    p_user_id uuid,
    p_subject_id uuid,
    p_through date
)
RETURNS integer
LANGUAGE plpgsql
STABLE
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_start date;
    v_total integer;
BEGIN
    SELECT s.start_date INTO v_start
    FROM public.users u
    JOIN public.semester_config s ON s.id = u.semester_id
    WHERE u.id = p_user_id;

    IF v_start IS NULL OR p_through IS NULL OR p_through < v_start THEN
        RETURN 0;
    END IF;

    SELECT COALESCE(SUM(public.nobunk_session_count(p_user_id, p_subject_id, d::date)), 0)
    INTO v_total
    FROM generate_series(v_start, p_through, interval '1 day') AS d;

    RETURN v_total;
END;
$$;

-- ── Attendance record guard ─────────────────────────────────────────

CREATE OR REPLACE FUNCTION public.validate_attendance_record()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_count integer;
    v_session_index integer;
    v_baseline public.attendance_baselines%ROWTYPE;
    v_created_date date;
BEGIN
    -- Trusted maintenance (service_role / postgres) may repair data.
    IF COALESCE(current_setting('request.jwt.claim.role', true), '') = 'service_role'
       OR session_user IN ('postgres', 'service_role') THEN
        RETURN NEW;
    END IF;

    IF NEW.status = 'cancelled' THEN
        RAISE EXCEPTION 'attendance row rejected: cancelled is server-managed'
            USING ERRCODE = '23514';
    END IF;

    v_count := public.nobunk_session_count(NEW.user_id, NEW.subject_id, NEW.date);
    IF v_count <= 0 THEN
        RAISE EXCEPTION 'attendance row rejected: no scheduled session for this subject/date'
            USING ERRCODE = '23514';
    END IF;

    -- session_index is optional for this migration: 014 can be applied before
    -- 013 to harden the aggregate path. Read it from the row JSON so the
    -- function compiles on a pre-013 schema.
    v_session_index := COALESCE((to_jsonb(NEW) ->> 'session_index')::integer, 0);

    IF v_session_index = 0 THEN
        IF NEW.session_count <> v_count THEN
            RAISE EXCEPTION 'attendance row rejected: aggregate session_count % does not match scheduled %',
                NEW.session_count, v_count
                USING ERRCODE = '23514';
        END IF;
    ELSE
        IF NEW.session_count <> 1 THEN
            RAISE EXCEPTION 'attendance row rejected: a slot row must have session_count = 1'
                USING ERRCODE = '23514';
        END IF;
        IF v_session_index > v_count THEN
            RAISE EXCEPTION 'attendance row rejected: session_index % exceeds scheduled sessions %',
                v_session_index, v_count
                USING ERRCODE = '23514';
        END IF;
    END IF;

    SELECT * INTO v_baseline
    FROM public.attendance_baselines
    WHERE user_id = NEW.user_id AND subject_id = NEW.subject_id;

    IF FOUND THEN
        IF v_baseline.as_of_date IS NOT NULL THEN
            IF NEW.date <= v_baseline.as_of_date THEN
                RAISE EXCEPTION 'attendance row rejected: date is covered by the onboarding baseline'
                    USING ERRCODE = '23514';
            END IF;
        ELSIF v_baseline.created_at IS NOT NULL THEN
            v_created_date := (v_baseline.created_at AT TIME ZONE 'Asia/Kolkata')::date;
            IF NEW.date < v_created_date THEN
                RAISE EXCEPTION 'attendance row rejected: date predates the legacy baseline'
                    USING ERRCODE = '23514';
            END IF;
        ELSE
            RAISE EXCEPTION 'attendance row rejected: baseline has no usable coverage date'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_records_validate ON attendance_records;
CREATE TRIGGER trg_records_validate
    BEFORE INSERT OR UPDATE
    ON attendance_records
    FOR EACH ROW EXECUTE FUNCTION public.validate_attendance_record();

-- ── Baseline guard ──────────────────────────────────────────────────

CREATE OR REPLACE FUNCTION public.validate_attendance_baseline()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
DECLARE
    v_scheduled integer;
BEGIN
    IF COALESCE(current_setting('request.jwt.claim.role', true), '') = 'service_role'
       OR session_user IN ('postgres', 'service_role') THEN
        RETURN NEW;
    END IF;

    IF NEW.as_of_date IS NOT NULL THEN
        IF NEW.as_of_date > public.nobunk_local_today() THEN
            RAISE EXCEPTION 'baseline rejected: as_of_date cannot be in the future'
                USING ERRCODE = '23514';
        END IF;

        v_scheduled := public.nobunk_scheduled_count_through(
            NEW.user_id, NEW.subject_id, NEW.as_of_date
        );
        IF NEW.conducted > v_scheduled THEN
            RAISE EXCEPTION 'baseline rejected: conducted % exceeds scheduled % through %',
                NEW.conducted, v_scheduled, NEW.as_of_date
                USING ERRCODE = '23514';
        END IF;

        IF EXISTS (
            SELECT 1 FROM public.attendance_records r
            WHERE r.user_id = NEW.user_id
              AND r.subject_id = NEW.subject_id
              AND r.date <= NEW.as_of_date
        ) THEN
            RAISE EXCEPTION 'baseline rejected: existing records fall inside the coverage window'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_baselines_validate ON attendance_baselines;
CREATE TRIGGER trg_baselines_validate
    BEFORE INSERT OR UPDATE OF user_id, subject_id, conducted, present, as_of_date
    ON attendance_baselines
    FOR EACH ROW EXECUTE FUNCTION public.validate_attendance_baseline();

-- ── User profile guard ──────────────────────────────────────────────

CREATE OR REPLACE FUNCTION public.validate_user_profile()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $$
BEGIN
    IF COALESCE(current_setting('request.jwt.claim.role', true), '') = 'service_role'
       OR session_user IN ('postgres', 'service_role') THEN
        RETURN NEW;
    END IF;

    IF NEW.semester_id IS NOT NULL
       AND (NEW.section IS DISTINCT FROM OLD.section
            OR NEW.batch IS DISTINCT FROM OLD.batch) THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.timetable_entries te
            WHERE te.semester_id = NEW.semester_id
              AND te.section = NEW.section
              AND (te.batch IS NULL OR te.batch = NEW.batch)
        ) THEN
            RAISE EXCEPTION 'user profile rejected: cohort is not part of the semester timetable'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    IF NEW.onboarded AND NOT OLD.onboarded THEN
        IF NOT EXISTS (
            SELECT 1 FROM public.attendance_baselines b WHERE b.user_id = NEW.id
        ) THEN
            RAISE EXCEPTION 'user profile rejected: onboarded requires a baseline'
                USING ERRCODE = '23514';
        END IF;
    END IF;

    RETURN NEW;
END;
$$;

DROP TRIGGER IF EXISTS trg_users_validate_profile ON users;
CREATE TRIGGER trg_users_validate_profile
    BEFORE UPDATE OF section, batch, onboarded
    ON users
    FOR EACH ROW EXECUTE FUNCTION public.validate_user_profile();

-- ── Constraints ─────────────────────────────────────────────────────

ALTER TABLE users
    DROP CONSTRAINT IF EXISTS users_attendance_target_allowed;
ALTER TABLE users
    ADD CONSTRAINT users_attendance_target_allowed
    CHECK (attendance_target IN (75, 80, 85)) NOT VALID;

ALTER TABLE attendance_records
    DROP CONSTRAINT IF EXISTS attendance_records_status_not_cancelled;
ALTER TABLE attendance_records
    ADD CONSTRAINT attendance_records_status_not_cancelled
    CHECK (status <> 'cancelled') NOT VALID;

-- The API never deletes a baseline; deleting one would silently re-count
-- records that the baseline covers. Keep INSERT/UPDATE for the FastAPI path.
REVOKE DELETE ON attendance_baselines FROM anon, authenticated;

-- ── Capability registry ─────────────────────────────────────────────
-- Read-only capability rows let /api/ready distinguish "014 not applied"
-- from "database unreachable" without exposing catalog internals.
CREATE TABLE IF NOT EXISTS schema_capabilities (
    capability TEXT PRIMARY KEY,
    applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

ALTER TABLE schema_capabilities ENABLE ROW LEVEL SECURITY;

DROP POLICY IF EXISTS "shared_read_schema_capabilities" ON schema_capabilities;
CREATE POLICY "shared_read_schema_capabilities" ON schema_capabilities
    FOR SELECT TO anon, authenticated USING (true);

REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON schema_capabilities
    FROM anon, authenticated;
GRANT SELECT ON schema_capabilities TO anon, authenticated;

INSERT INTO schema_capabilities (capability)
VALUES ('database_boundary_rules')
ON CONFLICT (capability) DO NOTHING;

-- ── Function privileges ─────────────────────────────────────────────
REVOKE ALL ON FUNCTION public.nobunk_local_today() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.nobunk_event_end_date(text) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.nobunk_effective_dow(uuid, date) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.nobunk_is_blackout(uuid, date) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.nobunk_session_count(uuid, uuid, date) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.nobunk_scheduled_count_through(uuid, uuid, date) FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.validate_attendance_record() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.validate_attendance_baseline() FROM PUBLIC, anon, authenticated;
REVOKE ALL ON FUNCTION public.validate_user_profile() FROM PUBLIC, anon, authenticated;

COMMIT;
