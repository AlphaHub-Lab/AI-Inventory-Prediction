-- ============================================================================
-- Stockwise Legacy Database & Schema Cleanup Runbook (BACKUP-FIRST)
-- ============================================================================
-- WARNING:
--   DO NOT execute this script blindly or in CI/CD.
--   All destructive DROP statements are intentionally commented out below.
--   Run step-by-step manually only AFTER verifying backups and confirming the
--   live application runs exclusively against canonical `postgres` (public) and
--   the five shared `master_*` catalog databases.
--
-- Targets covered by this runbook:
--   1. Stale databases:
--        - inventory_system
--        - local_business_1
--        - local_business_3
--        - admin_db
--   2. Eight legacy logical schemas inside `postgres` (from old SQL migrations):
--        - grocery_local, grocery_master
--        - medical_local, medical_master
--        - food_local, food_master
--        - stationery_local, stationery_master
--   3. Deprecated `catalog` schema and ~30 extra legacy `public` tables
--      (outside the canonical Alembic baseline, including `public.stores`,
--      `public.store_memberships`, and `public.audit_log`) — verify unused
--      before archiving and dropping.
--
-- Never hardcode passwords or commit connection strings into source control.
-- Export MIGRATION_DATABASE_URL (owner/admin role) in your shell before running.
-- ============================================================================

-- ----------------------------------------------------------------------------
-- STEP 1: Pre-flight inspection (read-only, safe to run first)
-- ----------------------------------------------------------------------------
-- Verify canonical Alembic revision on `postgres`:
SELECT version_num FROM public.alembic_version;
-- Expected: 0004_optimize_rls_and_indexes

-- Inspect all physical databases on the cluster:
SELECT datname, pg_size_pretty(pg_database_size(datname)) AS size
FROM pg_database
WHERE datname IN (
    'postgres',
    'inventory_system',
    'local_business_1',
    'local_business_3',
    'admin_db',
    'master_medical',
    'master_grocery',
    'master_restaurant',
    'master_stationery',
    'master_dairy'
)
ORDER BY datname;

-- Inspect active connections targeting legacy databases:
SELECT datname, usename, application_name, state, count(*) AS sessions
FROM pg_stat_activity
WHERE datname IN ('inventory_system', 'local_business_1', 'local_business_3', 'admin_db')
GROUP BY datname, usename, application_name, state
ORDER BY datname;

-- Inspect the 8 legacy schemas and table counts inside `postgres`:
SELECT table_schema, count(*) AS table_count
FROM information_schema.tables
WHERE table_schema IN (
    'grocery_local', 'grocery_master',
    'medical_local', 'medical_master',
    'food_local', 'food_master',
    'stationery_local', 'stationery_master',
    'catalog'
)
GROUP BY table_schema
ORDER BY table_schema;

-- Inspect any database_registry pointers referencing retired databases:
SELECT id, database_name, database_type, business_type, business_id, status
FROM public.database_registry
ORDER BY database_type, database_name;

-- Check for views/rules in `public` that depend on legacy schemas or `catalog`:
SELECT DISTINCT
    dependent_ns.nspname AS dependent_schema,
    dependent_view.relname AS dependent_view,
    source_ns.nspname AS referenced_schema,
    source_table.relname AS referenced_object
FROM pg_depend d
JOIN pg_rewrite rw ON rw.oid = d.objid
JOIN pg_class dependent_view ON dependent_view.oid = rw.ev_class
JOIN pg_namespace dependent_ns ON dependent_ns.oid = dependent_view.relnamespace
JOIN pg_class source_table ON source_table.oid = d.refobjid
JOIN pg_namespace source_ns ON source_ns.oid = source_table.relnamespace
WHERE source_ns.nspname IN (
    'grocery_local', 'grocery_master',
    'medical_local', 'medical_master',
    'food_local', 'food_master',
    'stationery_local', 'stationery_master',
    'catalog'
)
  AND dependent_ns.nspname = 'public'
ORDER BY 1, 2, 3, 4;

-- Check for foreign tables / FDWs pointing at legacy databases:
SELECT srvname, fdwname
FROM pg_foreign_server s
JOIN pg_foreign_data_wrapper w ON w.oid = s.srvfdw
ORDER BY srvname;

-- ----------------------------------------------------------------------------
-- STEP 2: Archive backups BEFORE dropping anything (run in shell, not psql)
-- ----------------------------------------------------------------------------
-- Replace <OWNER_USER>, <HOST>, <PORT>, and <BACKUP_DIR> with real values.
--
-- mkdir -p "<BACKUP_DIR>"
--
-- # 2a. Full custom-format dumps of the four stale databases:
-- for db in inventory_system local_business_1 local_business_3 admin_db; do
--   pg_dump --format=custom --no-owner --no-acl \
--     --host="<HOST>" --port="<PORT>" --username="<OWNER_USER>" \
--     --dbname="$db" --file="<BACKUP_DIR>/${db}.dump"
--   pg_restore --list "<BACKUP_DIR>/${db}.dump" > "<BACKUP_DIR>/${db}.toc.txt"
-- done
--
-- # 2b. Archive all 8 legacy schemas and deprecated catalog schema from `postgres`:
-- pg_dump --format=custom --no-owner --no-acl \
--   --host="<HOST>" --port="<PORT>" --username="<OWNER_USER>" \
--   --dbname="postgres" \
--   --schema=grocery_local --schema=grocery_master \
--   --schema=medical_local --schema=medical_master \
--   --schema=food_local --schema=food_master \
--   --schema=stationery_local --schema=stationery_master \
--   --schema=catalog \
--   --file="<BACKUP_DIR>/postgres_legacy_schemas_and_catalog.dump"
-- pg_restore --list "<BACKUP_DIR>/postgres_legacy_schemas_and_catalog.dump" \
--   > "<BACKUP_DIR>/postgres_legacy_schemas_and_catalog.toc.txt"
--
-- Verify every *.dump file is non-empty and every *.toc.txt contains expected
-- tables before moving backups to durable archival storage.

-- ----------------------------------------------------------------------------
-- STEP 3: Quarantine stale databases (optional soak period before DROP)
-- ----------------------------------------------------------------------------
-- Run connected to `postgres` as owner/superuser. Revoking CONNECT lets you
-- verify over 24-72 hours that no service or scheduled job still connects.
--
-- REVOKE CONNECT ON DATABASE inventory_system FROM PUBLIC;
-- REVOKE CONNECT ON DATABASE local_business_1 FROM PUBLIC;
-- REVOKE CONNECT ON DATABASE local_business_3 FROM PUBLIC;
-- REVOKE CONNECT ON DATABASE admin_db FROM PUBLIC;
--
-- SELECT pg_terminate_backend(pid)
-- FROM pg_stat_activity
-- WHERE datname IN ('inventory_system', 'local_business_1', 'local_business_3', 'admin_db')
--   AND pid <> pg_backend_pid();

-- ----------------------------------------------------------------------------
-- STEP 4: Drop the four stale databases (run ONE AT A TIME, outside a tx)
-- ----------------------------------------------------------------------------
-- PostgreSQL forbids DROP DATABASE inside BEGIN...COMMIT.
-- Uncomment ONLY after Step 2 backups are verified and Step 3 soak succeeded.
--
-- DROP DATABASE IF EXISTS local_business_1;
-- DROP DATABASE IF EXISTS local_business_3;
-- DROP DATABASE IF EXISTS inventory_system;
-- DROP DATABASE IF EXISTS admin_db;

-- ----------------------------------------------------------------------------
-- STEP 5: Drop the 8 legacy schemas inside `postgres`
-- ----------------------------------------------------------------------------
-- Uncomment ONLY after verifying postgres_legacy_8_schemas.dump is restorable
-- and all catalog data lives in master_medical, master_grocery,
-- master_restaurant, master_stationery, and master_dairy.
--
-- BEGIN;
-- DROP SCHEMA IF EXISTS grocery_local CASCADE;
-- DROP SCHEMA IF EXISTS grocery_master CASCADE;
-- DROP SCHEMA IF EXISTS medical_local CASCADE;
-- DROP SCHEMA IF EXISTS medical_master CASCADE;
-- DROP SCHEMA IF EXISTS food_local CASCADE;
-- DROP SCHEMA IF EXISTS food_master CASCADE;
-- DROP SCHEMA IF EXISTS stationery_local CASCADE;
-- DROP SCHEMA IF EXISTS stationery_master CASCADE;
-- COMMIT;
--
-- Optional follow-up review (do NOT drop until verified unused):
-- Older startup code created RLS-bypassing views under `catalog.*` inside
-- `postgres`, and legacy SQL migrations left ~30 extra tables in `public`
-- outside the canonical Alembic schema (including `public.stores`,
-- `public.store_memberships`, and `public.audit_log`). List all unexpected
-- `public` tables and inspect dependencies before archiving and removing them:
--   SELECT table_name
--   FROM information_schema.tables
--   WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
--   ORDER BY table_name;
--   DROP SCHEMA IF EXISTS catalog CASCADE;
--   DROP TABLE IF EXISTS public.store_memberships;
--   DROP TABLE IF EXISTS public.audit_log;
--   DROP TABLE IF EXISTS public.stores;

-- ----------------------------------------------------------------------------
-- STEP 6: Retire stale entries in public.database_registry
-- ----------------------------------------------------------------------------
-- Uncomment after dropping the corresponding databases in Step 4 so the
-- registry never points to non-existent databases as 'active'.
--
-- BEGIN;
-- UPDATE public.database_registry
-- SET status = 'inactive'
-- WHERE database_name IN ('admin_db', 'local_business_1', 'local_business_3', 'inventory_system');
-- COMMIT;

-- ----------------------------------------------------------------------------
-- STEP 7: Post-cleanup verification
-- ----------------------------------------------------------------------------
SELECT datname
FROM pg_database
WHERE datistemplate = false
ORDER BY datname;

SELECT schema_name
FROM information_schema.schemata
WHERE schema_name IN (
    'grocery_local', 'grocery_master',
    'medical_local', 'medical_master',
    'food_local', 'food_master',
    'stationery_local', 'stationery_master',
    'catalog'
)
ORDER BY schema_name;

-- ----------------------------------------------------------------------------
-- STEP 8: Emergency rollback / restore commands (run in shell)
-- ----------------------------------------------------------------------------
-- # Restore one dropped database:
-- createdb --host="<HOST>" --port="<PORT>" --username="<OWNER_USER>" "<DB_NAME>"
-- pg_restore --no-owner --no-acl \
--   --host="<HOST>" --port="<PORT>" --username="<OWNER_USER>" \
--   --dbname="<DB_NAME>" "<BACKUP_DIR>/<DB_NAME>.dump"
--
-- # Restore the 8 legacy schemas into `postgres`:
-- pg_restore --no-owner --no-acl \
--   --host="<HOST>" --port="<PORT>" --username="<OWNER_USER>" \
--   --dbname="postgres" "<BACKUP_DIR>/postgres_legacy_8_schemas.dump"
