-- NoBunk — emergency rollback for 2026-12-05 boundary cleanup
--
-- Preferred rollback is restoring the verified pre-migration backup. This
-- targeted rollback exists for the case where a full restore is not feasible.
-- It re-inserts the archived baseline-covered records and restores the old
-- session_count values. It temporarily bypasses the 014 triggers because the
-- archived rows intentionally violate the new baseline-coverage rule.
--
-- Requires a superuser connection (session_replication_role = replica).
-- Run only with explicit operator approval.

BEGIN;

SET LOCAL lock_timeout = '10s';
SET LOCAL statement_timeout = '60s';
SET LOCAL session_replication_role = replica;

INSERT INTO public.attendance_records
    (id, user_id, subject_id, date, status, session_count, session_index, created_at)
SELECT record_id, user_id, subject_id, date, status, session_count,
       session_index, created_at
FROM remediation.attendance_records_archive_20261205
WHERE reason = 'baseline_covered_duplicate_20261205'
ON CONFLICT (id) DO NOTHING;

UPDATE public.attendance_records r
SET session_count = c.old_session_count
FROM remediation.attendance_session_count_corrections_20261205 c
WHERE r.id = c.record_id
  AND r.session_count = c.new_session_count;

SET LOCAL session_replication_role = origin;

DO $$
DECLARE
    archived_count integer;
    restored_count integer;
BEGIN
    SELECT count(*) INTO archived_count
    FROM remediation.attendance_records_archive_20261205
    WHERE reason = 'baseline_covered_duplicate_20261205';

    SELECT count(*) INTO restored_count
    FROM public.attendance_records r
    JOIN remediation.attendance_records_archive_20261205 a
      ON a.record_id = r.id
    WHERE a.reason = 'baseline_covered_duplicate_20261205';

    IF restored_count <> archived_count THEN
        RAISE EXCEPTION
            'rollback verification failed: archived=%, restored=%',
            archived_count, restored_count;
    END IF;
END $$;

COMMIT;
