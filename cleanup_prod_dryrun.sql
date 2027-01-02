-- ═══════════════════════════════════════════════════════════════
-- PRODUCTION CLEANUP — Users + Tests
-- Actual table names from \dt output
-- ═══════════════════════════════════════════════════════════════

BEGIN;

\echo ''
\echo '═══════════════════════════════════════════════'
\echo '  BEFORE CLEANUP'
\echo '═══════════════════════════════════════════════'

SELECT 'ukvi_test_sessions'   AS table_name, COUNT(*)::int AS rows FROM ukvi_test_sessions
UNION ALL SELECT 'ukvi_test_results',        COUNT(*)::int FROM ukvi_test_results
UNION ALL SELECT 'ukvi_b2b_students',        COUNT(*)::int FROM ukvi_b2b_students
UNION ALL SELECT 'ukvi_b2b_partners',        COUNT(*)::int FROM ukvi_b2b_partners
UNION ALL SELECT 'ukvi_b2b_purchases',       COUNT(*)::int FROM ukvi_b2b_purchases
UNION ALL SELECT 'ukvi_b2b_transactions',    COUNT(*)::int FROM ukvi_b2b_transactions
UNION ALL SELECT 'ukvi_generation_jobs',     COUNT(*)::int FROM ukvi_generation_jobs
UNION ALL SELECT 'ukvi_subscriptions',       COUNT(*)::int FROM ukvi_subscriptions
UNION ALL SELECT 'ukvi_users (non-admin)',   COUNT(*)::int FROM ukvi_users WHERE id != 1
UNION ALL SELECT 'users (non-admin)',        COUNT(*)::int FROM users      WHERE id != 1
UNION ALL SELECT 'pte_users (non-admin)',    COUNT(*)::int FROM pte_users  WHERE id != 1
UNION ALL SELECT 'test_sessions',            COUNT(*)::int FROM test_sessions
UNION ALL SELECT 'test_results',             COUNT(*)::int FROM test_results
UNION ALL SELECT 'pte_test_sessions',        COUNT(*)::int FROM pte_test_sessions
UNION ALL SELECT 'pte_test_results',         COUNT(*)::int FROM pte_test_results;

-- ═══ 1. TRUNCATE — child/test tables (CASCADE handles FKs) ═══
-- These are safe to fully wipe (no admin data inside)
TRUNCATE TABLE
    ukvi_test_sessions,
    ukvi_test_results,
    ukvi_b2b_students,
    ukvi_b2b_partners,
    ukvi_b2b_purchases,
    ukvi_b2b_transactions,
    ukvi_generation_jobs,
    ukvi_subscriptions,
    test_sessions,
    test_results,
    subscriptions,
    user_test_bank_usage,
    pte_test_sessions,
    pte_test_results,
    pte_subscriptions,
    pte_user_pool_progress,
    pte_user_test_bank_usage,
    push_subscriptions,
    pending_payments
RESTART IDENTITY CASCADE;

-- ═══ 2. DELETE non-admin users (KEEP id=1) ═══
DELETE FROM ukvi_users WHERE id != 1;
DELETE FROM users      WHERE id != 1;
DELETE FROM pte_users  WHERE id != 1;

-- ═══ 3. Reset sequences (id=1 preserved, next insert = id=2) ═══
SELECT setval('ukvi_users_id_seq', 1, true);
SELECT setval('users_id_seq',      1, true);
SELECT setval('pte_users_id_seq',  1, true);

\echo ''
\echo '═══════════════════════════════════════════════'
\echo '  AFTER CLEANUP'
\echo '═══════════════════════════════════════════════'

SELECT 'ukvi_test_sessions'   AS table_name, COUNT(*)::int AS rows FROM ukvi_test_sessions
UNION ALL SELECT 'ukvi_test_results',        COUNT(*)::int FROM ukvi_test_results
UNION ALL SELECT 'ukvi_b2b_students',        COUNT(*)::int FROM ukvi_b2b_students
UNION ALL SELECT 'ukvi_b2b_partners',        COUNT(*)::int FROM ukvi_b2b_partners
UNION ALL SELECT 'ukvi_b2b_purchases',       COUNT(*)::int FROM ukvi_b2b_purchases
UNION ALL SELECT 'ukvi_b2b_transactions',    COUNT(*)::int FROM ukvi_b2b_transactions
UNION ALL SELECT 'ukvi_generation_jobs',     COUNT(*)::int FROM ukvi_generation_jobs
UNION ALL SELECT 'ukvi_subscriptions',       COUNT(*)::int FROM ukvi_subscriptions
UNION ALL SELECT 'ukvi_users (non-admin)',   COUNT(*)::int FROM ukvi_users WHERE id != 1
UNION ALL SELECT 'users (non-admin)',        COUNT(*)::int FROM users      WHERE id != 1
UNION ALL SELECT 'pte_users (non-admin)',    COUNT(*)::int FROM pte_users  WHERE id != 1
UNION ALL SELECT 'test_sessions',            COUNT(*)::int FROM test_sessions
UNION ALL SELECT 'test_results',             COUNT(*)::int FROM test_results
UNION ALL SELECT 'pte_test_sessions',        COUNT(*)::int FROM pte_test_sessions
UNION ALL SELECT 'pte_test_results',         COUNT(*)::int FROM pte_test_results;

\echo ''
\echo '═══════════════════════════════════════════════'
\echo '  ADMIN USER CHECK (must show 1 row)'
\echo '═══════════════════════════════════════════════'

SELECT id, username, email FROM users WHERE id = 1;

-- ═══ Confirm ═══
ROLLBACK;

\echo ''
\echo '✅ Cleanup complete'
