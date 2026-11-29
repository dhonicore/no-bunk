# One-time fix: merge stale seed/dev user row into the real Google identity
#
# WHEN TO RUN THIS: login returns
#   API 409: {"detail":"This login's email address is already registered ..."}
# That means a row with your Google email exists under a DIFFERENT id
# (in practice: the dev-seed row id `b0000000-...` holding a reserved
# `dev-user-b0000000@placeholder.invalid` fixture email,
# while Supabase Auth issued your login a fresh UUID).
#
# WHAT IT DOES: moves that row's attendance to your real auth UUID, deletes
# the emptied stale row, and frees the email so first-login provisioning
# succeeds on your next login. Nothing is deleted except the emptied stale
# row; attendance is moved, never dropped.
#
# HOW: Supabase Dashboard → SQL Editor → paste each STEP and Run.
# Replace the three placeholders first:
#   <GOOGLE_EMAIL> — your real Google email (never a .invalid fixture address)
#   <JWT_SUB>      — the `sub` claim of your access token. Get it at jwt.io:
#                    DevTools → Application → Local Storage → copy the
#                    supabase access token → paste at jwt.io → copy `sub`.
#   <STALE_ID>     — the id from STEP 0 (expect b0000000-...).

# ═══════════════════════════════════════════════════════════════
# STEP 0 — INSPECT (read-only, safe to run anytime)
# ═══════════════════════════════════════════════════════════════

SELECT id, email, name, section, batch, attendance_target,
       onboarded, semester_id, created_at
FROM users
WHERE email = '<GOOGLE_EMAIL>';
-- EXPECT: exactly ONE row (the stale/seed row).
-- If more than one row shares the email, STOP — reconcile manually.

SELECT 'records' AS kind, count(*) AS n
FROM attendance_records WHERE user_id = '<STALE_ID>'
UNION ALL
SELECT 'baselines', count(*)
FROM attendance_baselines WHERE user_id = '<STALE_ID>';
-- EXPECT: the attendance to preserve (dev data shows 11 baselines).

SELECT count(*) AS users_with_jwt_sub FROM users WHERE id = '<JWT_SUB>';
SELECT count(*) AS records_with_jwt_sub FROM attendance_records WHERE user_id = '<JWT_SUB>';
SELECT count(*) AS baselines_with_jwt_sub FROM attendance_baselines WHERE user_id = '<JWT_SUB>';
-- EXPECT: all zeros (first-time login owns nothing yet).
-- If any is non-zero, STOP — manual merge needed.

# ═══════════════════════════════════════════════════════════════
# STEP 1 — MERGE (transactional; verify output, then COMMIT —
#                run ROLLBACK instead if anything looks wrong)
# ═══════════════════════════════════════════════════════════════

BEGIN;

-- Guard: abort if the JWT identity unexpectedly owns anything.
DO $$ BEGIN
  IF (SELECT count(*) FROM users WHERE id = '<JWT_SUB>') > 0 THEN
    RAISE EXCEPTION 'users row already exists for % — aborting', '<JWT_SUB>';
  END IF;
  IF (SELECT count(*) FROM attendance_records WHERE user_id = '<JWT_SUB>') > 0
     OR (SELECT count(*) FROM attendance_baselines WHERE user_id = '<JWT_SUB>') > 0 THEN
    RAISE EXCEPTION 'JWT identity % already owns attendance — manual merge required, aborting', '<JWT_SUB>';
  END IF;
END $$;

-- 1. Create the real identity row, copying profile prefs from the stale row.
--    Temp email keeps users_email_key satisfied until the stale row is gone.
INSERT INTO users (id, email, name, section, batch, attendance_target, onboarded, semester_id)
SELECT '<JWT_SUB>'::uuid,
       'merge-<JWT_SUB>@placeholder.invalid',
       name, section, batch, attendance_target,
       FALSE,               -- one clean onboarding pass; baselines are preserved
       semester_id
FROM users WHERE id = '<STALE_ID>';

-- 2. Move attendance to the real identity (FK-safe: the parent row now exists).
UPDATE attendance_records SET user_id = '<JWT_SUB>' WHERE user_id = '<STALE_ID>';
UPDATE attendance_baselines SET user_id = '<JWT_SUB>' WHERE user_id = '<STALE_ID>';

-- 3. Delete the emptied stale row (frees the email; CASCADE deletes nothing now).
DELETE FROM users WHERE id = '<STALE_ID>';

-- 4. Claim the real email (unique again after step 3).
UPDATE users SET email = '<GOOGLE_EMAIL>' WHERE id = '<JWT_SUB>';

-- 5. VERIFY before committing.
SELECT id, email, name, section, batch, onboarded, semester_id
FROM users WHERE id = '<JWT_SUB>';
-- EXPECT: one row, real email, onboarded=false.

SELECT 'records' AS kind, count(*) AS n
FROM attendance_records WHERE user_id = '<JWT_SUB>'
UNION ALL
SELECT 'baselines', count(*)
FROM attendance_baselines WHERE user_id = '<JWT_SUB>';
-- EXPECT: same counts as STEP 0 (data moved, not lost).

SELECT count(*) AS leftover_stale_rows FROM users WHERE id = '<STALE_ID>';
-- EXPECT: 0.

-- If everything above matches EXPECT, run:
COMMIT;
-- Otherwise run:
-- ROLLBACK;
