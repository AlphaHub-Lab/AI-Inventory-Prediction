# Supabase physical database layout

The live Supabase project now uses one PostgreSQL cluster with these databases:

| Database | Purpose | Current contents |
|---|---|---|
| `admin_db` | Application identities, businesses, roles, permissions, sessions, registry, audit and central app records | Alembic revision `0007_database_registry`; no businesses are registered yet |
| `master_medical` | Shared medical catalog | 86 products, 5 suppliers, 17 medical detail rows |
| `master_grocery` | Shared grocery catalog | 106 products, 5 suppliers |
| `master_restaurant` | Shared restaurant/food catalog | 110 products, 5 suppliers, restaurant ingredient/recipe/pricing tables |
| `master_stationery` | Shared stationery catalog | 105 products, 5 suppliers, 5 stationery detail rows |
| `master_dairy` | Shared dairy catalog | 11 dairy products, 5 suppliers, 11 expiry/storage detail rows |

Master catalog relations currently live under the `catalog` schema in their respective databases. Catalog rows were copied from the existing master schemas in the `postgres` database; the dairy catalog contains the dairy-related subset from the food catalog.

## Local databases

The design creates one `local_business_<business_id>` database per business. The live `admin_db.businesses` table is empty, so there were no local databases to create during setup. The registry is seeded with the admin and five master database entries; local entries are added when businesses are provisioned.

## Backend status and limitations

The backend runtime connects to database `postgres` with `DATABASE_TOPOLOGY=auto`, which selects shared-database mode. This differs from the older configuration described in the table above; the presence of physical `admin_db` and `master_*` databases does not mean application traffic is routed to `admin_db`. Business provisioning and core inventory APIs use the tenant-keyed shared application models. Master catalog reads route to their per-type `master_*` database.

Receipt intake, imported store products, and the reorder basket use tenant-scoped shared models. Migrations `0013_shared_receipts_purchases` and `0014_shared_reorder_basket` are applied to the live `postgres` application database (current Alembic revision `0014_shared_reorder_basket`). The runtime login is a non-superuser with `NOBYPASSRLS`; an unscoped query to the RLS-forced `products` and `reorder_basket_items` tables returned no rows. Read-only access to the `catalog` schema is granted in all five `master_*` databases; `master_grocery` connectivity was verified with 106 catalog products. Shared-mode API startup skips automatic DDL and seeding; use the separate migration URL for schema upgrades.

The older `database/migrations/*.sql` files bootstrap the former schema-per-type layout inside the single `postgres` database. They are not the provisioning mechanism for the physical database layout above. Those legacy schemas remain in `postgres` and were left intact to avoid deleting existing catalog or store data.

## Connection configuration

Keep the runtime connection in the ignored project `.env` file as `DATABASE_URL`, targeting `postgres` through the Supabase session pooler with the restricted `stockwise_app.<project-ref>` role. `MIGRATION_DATABASE_URL` holds the owner/admin connection for explicit Alembic commands only; never expose it to the running API. Never expose database credentials in frontend code, logs, or source control.
