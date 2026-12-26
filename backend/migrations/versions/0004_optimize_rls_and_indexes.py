"""Optimize PostgreSQL RLS policies, auth table isolation, CHECKs, and indexes.

Revision ID: 0004_optimize_rls_and_indexes
Revises: 0003_reporting_indexes
Create Date: 2026-12-26

Phase A (transactional):
  - Rewrite tenant_isolation policies on all UUID business_id tables (excluding
    users/businesses) plus database_registry to eliminate ::text casts and wrap
    current_setting() in (SELECT ...) InitPlans. Preserve master_* catalog read
    access ONLY for FOR SELECT on non-strict tables with nullable business_id.
  - Rewrite users split policies with case-insensitive lower(email) lookup.
  - Rewrite businesses policies with split SELECT (allowing lower(auth_email)
    EXISTS check) and strict super_admin write policies.
  - Enable + FORCE ROW LEVEL SECURITY on auth_sessions, user_permissions, and
    owner_email_verifications with scoped policies.
  - Ensure missing CHECK constraints exist on products and inventory_transactions.
  - Retire stale 'admin_db' entry in database_registry to 'inactive'.

Phase B (autocommit):
  - Build missing high-value composite, partial, and duplicate-guarded case-
    insensitive unique indexes CONCURRENTLY.
  - Drop 9 redundant single-column indexes CONCURRENTLY (when not backing a
    constraint).
"""
from __future__ import annotations

import logging

from alembic import op
import sqlalchemy as sa

revision = "0004_optimize_rls_and_indexes"
down_revision = "0003_reporting_indexes"
branch_labels = None
depends_on = None

logger = logging.getLogger("alembic.runtime.migration")

_STRICT_TENANT_ONLY_TABLES = (
    "supplier_purchases",
    "supplier_purchase_items",
    "tenant_receipt_imports",
    "tenant_receipt_import_items",
    "reorder_basket_items",
)

_MISSING_CHECK_CONSTRAINTS: tuple[tuple[str, str, str], ...] = (
    (
        "products",
        "ck_products_target_service_level",
        "target_service_level >= 0.5 AND target_service_level <= 0.999",
    ),
    (
        "inventory_transactions",
        "ck_inventory_stock_snapshot_consistent",
        "(stock_before IS NULL AND stock_after IS NULL) OR "
        "(stock_before IS NOT NULL AND stock_after IS NOT NULL AND stock_before >= 0 AND "
        "stock_after >= 0 AND stock_after - stock_before = quantity_delta)",
    ),
    (
        "inventory_transactions",
        "ck_inventory_weight_snapshot_consistent",
        "(weight_before_g IS NULL AND weight_after_g IS NULL) OR "
        "(weight_before_g IS NOT NULL AND weight_after_g IS NOT NULL AND weight_before_g >= 0 AND "
        "weight_after_g >= 0 AND weight_delta_g IS NOT NULL AND "
        "weight_after_g - weight_before_g = weight_delta_g)",
    ),
)

_GUARDED_UNIQUE_INDEXES: tuple[tuple[str, str, str], ...] = (
    ("uq_users_email_lower", "users", "lower(email)"),
    ("uq_businesses_owner_email_lower", "businesses", "lower(owner_email)"),
)

_CONCURRENT_INDEXES: tuple[tuple[str, str], ...] = (
    (
        "ix_owner_verif_email_open",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_owner_verif_email_open "
        "ON owner_email_verifications (lower(email), expires_at DESC) WHERE consumed_at IS NULL",
    ),
    (
        "ix_auth_sessions_active_user",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_auth_sessions_active_user "
        "ON auth_sessions (user_id, expires_at) WHERE revoked_at IS NULL",
    ),
    (
        "ix_products_business_master",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_products_business_master "
        "ON products (business_id, master_product_id) WHERE master_product_id IS NOT NULL",
    ),
    (
        "ix_products_business_expiry",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_products_business_expiry "
        "ON products (business_id, expiry_date) WHERE expiry_date IS NOT NULL",
    ),
    (
        "ix_inv_tx_business_created",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_inv_tx_business_created "
        "ON inventory_transactions (business_id, created_at DESC)",
    ),
    (
        "ix_inv_tx_business_type_created",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_inv_tx_business_type_created "
        "ON inventory_transactions (business_id, transaction_type, created_at DESC)",
    ),
    (
        "ix_inv_batches_biz_prod_recv",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_inv_batches_biz_prod_recv "
        "ON inventory_batches (business_id, product_id, received_date DESC, created_at DESC)",
    ),
    (
        "ix_checkout_tx_biz_created",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_checkout_tx_biz_created "
        "ON checkout_transactions (business_id, created_at DESC)",
    ),
    (
        "ix_waste_biz_calc_val",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_waste_biz_calc_val "
        "ON waste_predictions (business_id, calculated_for, estimated_value DESC)",
    ),
    (
        "ix_reorder_recs_biz_status_created",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_reorder_recs_biz_status_created "
        "ON reorder_recommendations (business_id, status, created_at DESC)",
    ),
    (
        "ix_reorder_basket_biz_updated",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_reorder_basket_biz_updated "
        "ON reorder_basket_items (business_id, updated_at DESC)",
    ),
    (
        "ix_audit_logs_biz_created",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_audit_logs_biz_created "
        "ON audit_logs (business_id, created_at DESC)",
    ),
    (
        "ix_audit_logs_created",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_audit_logs_created "
        "ON audit_logs (created_at DESC)",
    ),
    (
        "ix_chat_conv_biz_user_updated",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_chat_conv_biz_user_updated "
        "ON chatbot_conversations (business_id, user_id, updated_at DESC)",
    ),
    (
        "ix_chat_msg_conv_created",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_chat_msg_conv_created "
        "ON chatbot_messages (conversation_id, created_at)",
    ),
    (
        "ix_model_runs_biz_created",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_model_runs_biz_created "
        "ON model_runs (business_id, created_at DESC)",
    ),
    (
        "ix_receipt_imports_biz_hash_status",
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_receipt_imports_biz_hash_status "
        "ON tenant_receipt_imports (business_id, file_hash, processing_status)",
    ),
)

_REDUNDANT_SINGLE_COL_INDEXES: tuple[str, ...] = (
    "ix_categories_business_id",
    "ix_suppliers_business_id",
    "ix_products_business_id",
    "ix_supplier_purchases_business_id",
    "ix_inventory_transactions_business_id",
    "ix_sales_business_id",
    "ix_reorder_basket_items_business_id",
    "ix_user_permissions_user_id",
    "ix_forecasts_product_id",
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        return

    strict_tables_sql = ", ".join(f"'{t}'" for t in _STRICT_TENANT_ONLY_TABLES)

    # ------------------------------------------------------------------
    # Phase A: Transactional RLS policy rewrites, CHECKs, registry cleanup
    # ------------------------------------------------------------------
    # A1. Rewrite tenant_isolation on all UUID business_id tables (excluding users/businesses),
    #     including database_registry. Master catalog fallback is restricted to FOR SELECT on
    #     non-strict tables where business_id is nullable.
    op.execute(
        sa.text(f"""
            DO $$
            DECLARE
                target record;
                strict_expr text :=
                    'business_id = NULLIF((SELECT current_setting(''app.business_id'', true)), '''')::uuid '
                    'OR (SELECT current_setting(''app.super_admin'', true)) = ''true''';
                select_expr text;
            BEGIN
                FOR target IN
                    SELECT c.table_name, c.is_nullable
                    FROM information_schema.columns c
                    JOIN information_schema.tables t
                      ON t.table_schema = c.table_schema
                     AND t.table_name = c.table_name
                    WHERE c.table_schema = current_schema()
                      AND t.table_type = 'BASE TABLE'
                      AND c.column_name = 'business_id'
                      AND c.data_type = 'uuid'
                      AND c.table_name NOT IN ('users', 'businesses')
                LOOP
                    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', target.table_name);
                    EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', target.table_name);
                    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', target.table_name);
                    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_select ON %I', target.table_name);
                    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_insert ON %I', target.table_name);
                    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_update ON %I', target.table_name);
                    EXECUTE format('DROP POLICY IF EXISTS tenant_isolation_delete ON %I', target.table_name);

                    IF target.is_nullable = 'YES'
                       AND NOT (target.table_name = ANY (ARRAY[{strict_tables_sql}]))
                    THEN
                        select_expr :=
                            strict_expr
                            || ' OR (left(current_database(), 7) = ''master_'' AND business_id IS NULL)';
                        EXECUTE format(
                            'CREATE POLICY tenant_isolation_select ON %I FOR SELECT USING (%s)',
                            target.table_name, select_expr
                        );
                        EXECUTE format(
                            'CREATE POLICY tenant_isolation_insert ON %I FOR INSERT WITH CHECK (%s)',
                            target.table_name, strict_expr
                        );
                        EXECUTE format(
                            'CREATE POLICY tenant_isolation_update ON %I FOR UPDATE USING (%s) WITH CHECK (%s)',
                            target.table_name, strict_expr, strict_expr
                        );
                        EXECUTE format(
                            'CREATE POLICY tenant_isolation_delete ON %I FOR DELETE USING (%s)',
                            target.table_name, strict_expr
                        );
                    ELSE
                        EXECUTE format(
                            'CREATE POLICY tenant_isolation ON %I FOR ALL USING (%s) WITH CHECK (%s)',
                            target.table_name, strict_expr, strict_expr
                        );
                    END IF;
                END LOOP;
            END $$;
        """)
    )

    # A2. Rewrite users split policies with InitPlans and case-insensitive email match.
    op.execute(
        sa.text("""
            DO $$
            BEGIN
                IF to_regclass(format('%I.%I', current_schema(), 'users')) IS NOT NULL THEN
                    ALTER TABLE users ENABLE ROW LEVEL SECURITY;
                    ALTER TABLE users FORCE ROW LEVEL SECURITY;
                    DROP POLICY IF EXISTS tenant_isolation ON users;
                    DROP POLICY IF EXISTS tenant_users_select ON users;
                    DROP POLICY IF EXISTS tenant_users_insert ON users;
                    DROP POLICY IF EXISTS tenant_users_update ON users;
                    DROP POLICY IF EXISTS tenant_users_delete ON users;

                    CREATE POLICY tenant_users_select ON users
                        FOR SELECT
                        USING (
                            business_id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                            OR (SELECT current_setting('app.super_admin', true)) = 'true'
                            OR lower(email) = lower(NULLIF((SELECT current_setting('app.auth_email', true)), ''))
                        );

                    CREATE POLICY tenant_users_insert ON users
                        FOR INSERT
                        WITH CHECK (
                            business_id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                            OR (SELECT current_setting('app.super_admin', true)) = 'true'
                        );

                    CREATE POLICY tenant_users_update ON users
                        FOR UPDATE
                        USING (
                            business_id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                            OR (SELECT current_setting('app.super_admin', true)) = 'true'
                        )
                        WITH CHECK (
                            business_id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                            OR (SELECT current_setting('app.super_admin', true)) = 'true'
                        );

                    CREATE POLICY tenant_users_delete ON users
                        FOR DELETE
                        USING (
                            business_id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                            OR (SELECT current_setting('app.super_admin', true)) = 'true'
                        );
                END IF;
            END $$;
        """)
    )

    # A3. Rewrite businesses policies with split SELECT and super_admin-only writes.
    op.execute(
        sa.text("""
            DO $$
            BEGIN
                IF to_regclass(format('%I.%I', current_schema(), 'businesses')) IS NOT NULL THEN
                    ALTER TABLE businesses ENABLE ROW LEVEL SECURITY;
                    ALTER TABLE businesses FORCE ROW LEVEL SECURITY;
                    DROP POLICY IF EXISTS tenant_business_lookup ON businesses;
                    DROP POLICY IF EXISTS tenant_business_select ON businesses;
                    DROP POLICY IF EXISTS tenant_business_insert ON businesses;
                    DROP POLICY IF EXISTS tenant_business_update ON businesses;
                    DROP POLICY IF EXISTS tenant_business_delete ON businesses;

                    CREATE POLICY tenant_business_select ON businesses
                        FOR SELECT
                        USING (
                            id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                            OR (SELECT current_setting('app.super_admin', true)) = 'true'
                            OR EXISTS (
                                SELECT 1 FROM users
                                WHERE lower(users.email) = lower(NULLIF((SELECT current_setting('app.auth_email', true)), ''))
                                  AND users.business_id = businesses.id
                            )
                        );

                    CREATE POLICY tenant_business_insert ON businesses
                        FOR INSERT
                        WITH CHECK ((SELECT current_setting('app.super_admin', true)) = 'true');

                    CREATE POLICY tenant_business_update ON businesses
                        FOR UPDATE
                        USING ((SELECT current_setting('app.super_admin', true)) = 'true')
                        WITH CHECK ((SELECT current_setting('app.super_admin', true)) = 'true');

                    CREATE POLICY tenant_business_delete ON businesses
                        FOR DELETE
                        USING ((SELECT current_setting('app.super_admin', true)) = 'true');
                END IF;
            END $$;
        """)
    )

    # A4. Enable + FORCE RLS on auth_sessions, user_permissions, owner_email_verifications.
    op.execute(
        sa.text("""
            DO $$
            BEGIN
                IF to_regclass(format('%I.%I', current_schema(), 'auth_sessions')) IS NOT NULL THEN
                    ALTER TABLE auth_sessions ENABLE ROW LEVEL SECURITY;
                    ALTER TABLE auth_sessions FORCE ROW LEVEL SECURITY;
                    DROP POLICY IF EXISTS auth_sessions_tenant_isolation ON auth_sessions;
                    CREATE POLICY auth_sessions_tenant_isolation ON auth_sessions
                        FOR ALL
                        USING (
                            (SELECT current_setting('app.super_admin', true)) = 'true'
                            OR user_id IN (
                                SELECT id FROM users
                                WHERE business_id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                                   OR lower(email) = lower(NULLIF((SELECT current_setting('app.auth_email', true)), ''))
                            )
                        )
                        WITH CHECK (
                            (SELECT current_setting('app.super_admin', true)) = 'true'
                            OR user_id IN (
                                SELECT id FROM users
                                WHERE business_id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                                   OR lower(email) = lower(NULLIF((SELECT current_setting('app.auth_email', true)), ''))
                            )
                        );
                END IF;

                IF to_regclass(format('%I.%I', current_schema(), 'user_permissions')) IS NOT NULL THEN
                    ALTER TABLE user_permissions ENABLE ROW LEVEL SECURITY;
                    ALTER TABLE user_permissions FORCE ROW LEVEL SECURITY;
                    DROP POLICY IF EXISTS user_permissions_tenant_isolation ON user_permissions;
                    CREATE POLICY user_permissions_tenant_isolation ON user_permissions
                        FOR ALL
                        USING (
                            (SELECT current_setting('app.super_admin', true)) = 'true'
                            OR user_id IN (
                                SELECT id FROM users
                                WHERE business_id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                                   OR lower(email) = lower(NULLIF((SELECT current_setting('app.auth_email', true)), ''))
                            )
                        )
                        WITH CHECK (
                            (SELECT current_setting('app.super_admin', true)) = 'true'
                            OR user_id IN (
                                SELECT id FROM users
                                WHERE business_id = NULLIF((SELECT current_setting('app.business_id', true)), '')::uuid
                                   OR lower(email) = lower(NULLIF((SELECT current_setting('app.auth_email', true)), ''))
                            )
                        );
                END IF;

                IF to_regclass(format('%I.%I', current_schema(), 'owner_email_verifications')) IS NOT NULL THEN
                    ALTER TABLE owner_email_verifications ENABLE ROW LEVEL SECURITY;
                    ALTER TABLE owner_email_verifications FORCE ROW LEVEL SECURITY;
                    DROP POLICY IF EXISTS owner_email_verifications_admin_only ON owner_email_verifications;
                    CREATE POLICY owner_email_verifications_admin_only ON owner_email_verifications
                        FOR ALL
                        USING ((SELECT current_setting('app.super_admin', true)) = 'true')
                        WITH CHECK ((SELECT current_setting('app.super_admin', true)) = 'true');
                END IF;
            END $$;
        """)
    )

    # A5. Add missing canonical CHECK constraints idempotently.
    for tbl, name, expr in _MISSING_CHECK_CONSTRAINTS:
        escaped_expr = expr.replace("'", "''")
        op.execute(
            sa.text(f"""
                DO $$
                BEGIN
                    IF to_regclass(format('%I.%I', current_schema(), '{tbl}')) IS NOT NULL
                       AND NOT EXISTS (
                           SELECT 1 FROM pg_constraint
                           WHERE connamespace = current_schema()::regnamespace
                             AND conrelid = to_regclass(format('%I.%I', current_schema(), '{tbl}'))
                             AND conname = '{name}'
                       )
                    THEN
                        EXECUTE format(
                            'ALTER TABLE %I.%I ADD CONSTRAINT %I CHECK (%s)',
                            current_schema(), '{tbl}', '{name}', '{escaped_expr}'
                        );
                    END IF;
                END $$;
            """)
        )

    # A6. Retire legacy 'admin_db' entry in database_registry when still active.
    op.execute(
        sa.text("""
            DO $$
            BEGIN
                IF to_regclass(format('%I.%I', current_schema(), 'database_registry')) IS NOT NULL THEN
                    UPDATE database_registry
                    SET status = 'inactive'
                    WHERE database_name = 'admin_db' AND status = 'active';
                END IF;
            END $$;
        """)
    )

    # ------------------------------------------------------------------
    # Phase B: Concurrent index builds and redundant index drops
    # ------------------------------------------------------------------
    as_sql = op.get_context().as_sql
    with op.get_context().autocommit_block():
        for idx_name, table_name, expr in _GUARDED_UNIQUE_INDEXES:
            should_create = True
            if not as_sql:
                table_exists = bind.execute(
                    sa.text(
                        "SELECT to_regclass(format('%I.%I', current_schema(), CAST(:tbl AS text))) IS NOT NULL"
                    ),
                    {"tbl": table_name},
                ).scalar()
                if not table_exists:
                    should_create = False
                else:
                    has_dups = bind.execute(
                        sa.text(
                            f"SELECT EXISTS (SELECT 1 FROM {table_name} GROUP BY {expr} HAVING COUNT(*) > 1)"
                        )
                    ).scalar()
                    if has_dups:
                        logger.warning(
                            "Skipping %s because case-insensitive duplicates exist in %s (%s)",
                            idx_name,
                            table_name,
                            expr,
                        )
                        should_create = False
            if should_create:
                op.execute(
                    f"CREATE UNIQUE INDEX CONCURRENTLY IF NOT EXISTS {idx_name} ON {table_name} ({expr})"
                )

        for _idx_name, ddl in _CONCURRENT_INDEXES:
            op.execute(ddl)

        for idx_name in _REDUNDANT_SINGLE_COL_INDEXES:
            should_drop = True
            if not as_sql:
                backs_constraint = bind.execute(
                    sa.text("""
                        SELECT EXISTS (
                            SELECT 1
                            FROM pg_constraint c
                            JOIN pg_class idx ON idx.oid = c.conindid
                            WHERE c.connamespace = current_schema()::regnamespace
                              AND idx.relname = CAST(:idx_name AS text)
                        )
                    """),
                    {"idx_name": idx_name},
                ).scalar()
                if backs_constraint:
                    logger.warning(
                        "Skipping drop of %s because it backs a constraint", idx_name
                    )
                    should_drop = False
            if should_drop:
                op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {idx_name}")


def downgrade() -> None:
    raise RuntimeError(
        "0004_optimize_rls_and_indexes tightens RLS policies (including auth tables), "
        "adds CHECK constraints, and replaces redundant indexes. Back up and review "
        "before designing any rollback."
    )
