-- ============================================================================
-- Stockwise Baseline Parity Verification Script (READ-ONLY)
-- ============================================================================
-- Run this BEFORE stamping an existing database to `0001_baseline_schema` or
-- applying `0002_align_live_parity`. Zero writes, zero DDL.
-- ============================================================================

-- 1. Current Alembic revision
SELECT version_num FROM public.alembic_version;

-- 2. Verify database_registry.business_id type and non-NULL rows
SELECT
    c.table_name,
    c.column_name,
    c.data_type,
    (SELECT COUNT(*) FROM public.database_registry WHERE business_id IS NOT NULL) AS non_null_rows
FROM information_schema.columns c
WHERE c.table_schema = 'public'
  AND c.table_name = 'database_registry'
  AND c.column_name = 'business_id';

-- 3. Check CHECK constraints on core governance tables
SELECT conrelid::regclass::text AS table_name, conname, pg_get_constraintdef(oid) AS definition
FROM pg_constraint
WHERE connamespace = 'public'::regnamespace
  AND contype = 'c'
  AND conrelid::regclass::text IN ('businesses', 'users', 'database_registry', 'inventory_transactions', 'products')
ORDER BY table_name, conname;

-- 4. Inspect public.users RLS policies (expect split select/insert/update/delete after 0002)
SELECT policyname, cmd, qual, with_check
FROM pg_policies
WHERE schemaname = 'public' AND tablename = 'users'
ORDER BY policyname;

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

-- 6. Check any remaining unindexed FK columns in public
SELECT
    c.conrelid::regclass::text AS table_name,
    a.attname AS fk_column,
    c.confrelid::regclass::text AS referenced_table
FROM pg_constraint c
JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = ANY(c.conkey)
WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace
  AND NOT EXISTS (
      SELECT 1 FROM pg_index i
      WHERE i.indrelid = c.conrelid AND a.attnum = i.indkey[0]
  )
ORDER BY table_name, fk_column;

-- 7. Check RLS tables that are ENABLED but not FORCEd
SELECT c.relname AS unforced_rls_table
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'public' AND c.relkind = 'r'
  AND c.relrowsecurity AND NOT c.relforcerowsecurity
ORDER BY c.relname;
