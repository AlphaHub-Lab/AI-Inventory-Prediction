# Supabase Physical Database Layout

## Canonical Architecture

Stockwise runs in **shared-database mode** (`DATABASE_TOPOLOGY=auto` or `shared`) on PostgreSQL with the canonical operational schema in `postgres` (`public` schema), plus five immutable shared catalog databases:

| Database | Schema | Purpose | Role / Isolation |
|---|---|---|---|
| `postgres` | `public` | Canonical application database: businesses, users, roles, sessions, inventory, sales, checkout, forecasts, alerts, reorder basket, purchases, receipts, chatbot, audit logs | Tenant-keyed by UUID `business_id` with **forced PostgreSQL RLS**; runtime uses non-superuser `NOBYPASSRLS` role (`stockwise_app`) |
| `master_medical` | `catalog` | Shared medical product catalog (read-only) | Read-only catalog access |
| `master_grocery` | `catalog` | Shared grocery product catalog (read-only) | Read-only catalog access |
| `master_restaurant` | `catalog` | Shared restaurant/food product catalog (read-only) | Read-only catalog access |
| `master_stationery` | `catalog` | Shared stationery product catalog (read-only) | Read-only catalog access |
| `master_dairy` | `catalog` | Shared dairy product catalog (read-only) | Read-only catalog access |

`DATABASE_TOPOLOGY=dedicated` remains available only for PostgreSQL clusters where `CREATE DATABASE` is permitted. In dedicated mode, `provision_new_business_database()` creates `local_business_<id>` and runs the frozen Alembic baseline (`upgrade head`) programmatically rather than executing hand-maintained DDL.

## Frozen Alembic Baseline (`0001_baseline_schema`)

The former `0001..0015` Alembic chain has been replaced with a single frozen baseline revision:

- **File:** [0001_baseline_schema.py](../backend/migrations/versions/0001_baseline_schema.py)
- **Revision ID:** `0001_baseline_schema` (`down_revision = None`)
- **Explicit DDL:** Uses frozen `op.create_table(...)` definitions matching all 32 ORM tables in `backend/app/models.py` (never calls `Base.metadata.create_all()`).
- **Constraints & Indexes:** Includes `ck_businesses_supported_type` (supporting `medical`, `grocery`, `restaurant`, `food`, `stationery`, `dairy`, `clothing`, `others`), `ck_users_supported_role`, `ck_database_registry_*`, `ck_inventory_stock_snapshot_consistent`, `ck_inventory_weight_snapshot_consistent`, `ck_products_target_service_level`, and composite tenant uniqueness/query indexes.
- **PostgreSQL-only hardening (dialect-guarded):**
  - Enables and **forces** Row Level Security on all tenant-scoped tables and `businesses`.
  - Splits `users` RLS into `FOR SELECT` (permits `app.auth_email` for login lookup) and `FOR INSERT` / `FOR UPDATE` / `FOR DELETE` (require matching `app.business_id` or `app.super_admin = 'true'`).
  - Revokes all privileges and default privileges in `public` from Supabase `anon` and `authenticated` roles when present.
  - Grants least-privilege schema-qualified CRUD and sequence usage (plus default privileges) to `RUNTIME_DB_ROLE` (default `stockwise_app`), excluding `alembic_version`.
  - Dynamically adds covering B-tree indexes for any unindexed foreign-key columns in `public`.

### Applying or Stamping

- **Fresh database (PostgreSQL or SQLite):**
  ```bash
  cd backend
  alembic upgrade head   # applies 0001_baseline_schema -> 0002_align_live_parity
  ```
- **Existing live `postgres` database (already migrated through `0014`):**
  1. Run read-only checks in [verify_baseline_parity.sql](verify_baseline_parity.sql) and take a verified backup.
  2. Stamp the baseline and run the idempotent parity alignment migration (`0002_align_live_parity` converts `database_registry.business_id` from `integer` to `uuid` when all rows are `NULL`, restores missing `NOT NULL` constraints after checking zero `NULL` rows, adds the 5 missing `CHECK` constraints, and splits `public.users` RLS into `SELECT` vs write policies):
     ```bash
     cd backend
     alembic stamp 0001_baseline_schema
     alembic upgrade head
     ```
  Always execute Alembic CLI commands with `MIGRATION_DATABASE_URL` (owner/admin connection), never with the restricted runtime role.

## Runtime Schema Compatibility & Retired Tooling

- **`backend/app/schema_migration.py`** is strictly **SQLite-only** (for local tests and desktop development). On PostgreSQL, `ensure_schema_compatibility()` is an immediate no-op—all legacy PostgreSQL `ALTER TABLE` patches, `INTEGER business_id` statements, and RLS-bypassing `catalog.*` views in `postgres` have been removed.
- **`backend/app/database_manager.py`** no longer contains the stale `LOCAL_DB_DDL` snapshot; dedicated provisioning executes Alembic `upgrade head` programmatically.
- **`database/provision_local_schema.py`** has been deleted as obsolete.

## Legacy Databases & Schemas Cleanup

The following stale artifacts remain only until archived and retired manually:

- Stale databases: `inventory_system`, `local_business_1`, `local_business_3`, `admin_db`
- Eight legacy logical schemas inside `postgres`: `grocery_local`, `grocery_master`, `medical_local`, `medical_master`, `food_local`, `food_master`, `stationery_local`, `stationery_master`

Follow the backup-first manual runbook in [cleanup_legacy_dbs.sql](cleanup_legacy_dbs.sql) to dump (`pg_dump`), verify (`pg_restore --list`), quarantine, drop, and mark retired entries `'inactive'` in `public.database_registry`. Nothing in that script executes automatically, and all destructive statements are commented out by default.

## Connection Configuration

Keep connection strings in the ignored project `.env` file:

- `DATABASE_URL`: Runtime connection targeting `postgres` via the Supabase session pooler using the restricted `stockwise_app.<project-ref>` role (`NOBYPASSRLS`, non-superuser).
- `MIGRATION_DATABASE_URL`: Owner/admin connection used only for explicit Alembic commands and manual maintenance. Never expose it to the running API, frontend code, logs, or source control.
