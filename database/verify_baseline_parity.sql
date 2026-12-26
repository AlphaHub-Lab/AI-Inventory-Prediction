-- ============================================================================
-- Stockwise Baseline Parity Verification Script (READ-ONLY)
-- ============================================================================
-- Run this to verify live PostgreSQL parity after applying up to
-- `0004_optimize_rls_and_indexes`. Zero writes, zero DDL.
-- ============================================================================

-- 1. Current Alembic revision (expect: 0004_optimize_rls_and_indexes)
SELECT version_num FROM public.alembic_version;

-- 2. Verify database_registry.business_id type, non-NULL rows, and admin_db status
SELECT
    c.table_name,
    c.column_name,
    c.data_type,
    (SELECT COUNT(*) FROM public.database_registry WHERE business_id IS NOT NULL) AS non_null_rows,
    (SELECT status FROM public.database_registry WHERE database_name = 'admin_db') AS admin_db_status
FROM information_schema.columns c
WHERE c.table_schema = 'public'
  AND c.table_name = 'database_registry'
  AND c.column_name = 'business_id';

-- 3. Check CHECK constraints on core governance and operational tables
SELECT conrelid::regclass::text AS table_name, conname, pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE connamespace = 'public'::regnamespace
  AND contype = 'c'
  AND conrelid::regclass::text IN ('businesses', 'users', 'database_registry', 'inventory_transactions', 'products')
ORDER BY table_name, conname;

-- 4. Inspect public.users and public.businesses RLS policies (expect InitPlans, no ::text casts, lower(email))
SELECT tablename, policyname, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'public' AND tablename IN ('users', 'businesses')
ORDER BY tablename, policyname;

-- 4b. Flag any public RLS policy still using ::text casts or bare current_setting() without (SELECT ...)
SELECT tablename, policyname, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'public'
  AND (
      COALESCE(qual, '') LIKE '%::text%'
      OR COALESCE(with_check, '') LIKE '%::text%'
      OR (COALESCE(qual, '') LIKE '%current_setting(%' AND COALESCE(qual, '') NOT LIKE '%SELECT current_setting(%')
      OR (COALESCE(with_check, '') LIKE '%current_setting(%' AND COALESCE(with_check, '') NOT LIKE '%SELECT current_setting(%')
  )
ORDER BY tablename, policyname;

-- 4c. Verify ENABLE + FORCE RLS and policies on auth tables
SELECT
    c.relname AS table_name,
    c.relrowsecurity AS rls_enabled,
    c.relforcerowsecurity AS rls_forced,
    COUNT(p.policyname) AS policy_count
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
LEFT JOIN pg_policies p ON p.schemaname = n.nspname AND p.tablename = c.relname
WHERE n.nspname = 'public'
  AND c.relname IN ('auth_sessions', 'user_permissions', 'owner_email_verifications')
GROUP BY c.relname, c.relrowsecurity, c.relforcerowsecurity
ORDER BY c.relname;

-- 5. Confirm anon/authenticated have zero table access in public
SELECT c.relname AS exposed_table
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'r'
  AND (
      has_table_privilege('anon', c.oid, 'SELECT')
      OR has_table_privilege('anon', c.oid, 'INSERT')
      OR has_table_privilege('anon', c.oid, 'UPDATE')
      OR has_table_privilege('anon', c.oid, 'DELETE')
      OR has_table_privilege('authenticated', c.oid, 'SELECT')
  )
ORDER BY c.relname;

-- 6. Check any remaining unindexed FK columns in public (valid, non-partial indexes only)
SELECT
    c.conrelid::regclass::text AS table_name,
    a.attname AS fk_column,
    c.confrelid::regclass::text AS referenced_table
FROM pg_constraint c
JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace
  AND NOT EXISTS (
      SELECT 1 FROM pg_index i
      WHERE i.indrelid = c.conrelid
        AND i.indisvalid
        AND i.indpred IS NULL
        AND a.attnum = i.indkey[0]
  )
ORDER BY table_name, fk_column;

-- 7. Check RLS tables that are ENABLED but not FORCEd
SELECT c.relname AS unforced_rls_table
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'r'
  AND c.relrowsecurity AND NOT c.relforcerowsecurity
ORDER BY c.relname;
