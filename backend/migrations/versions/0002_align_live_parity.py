"""align existing production PostgreSQL databases with 0001_baseline_schema parity

Revision ID: 0002_align_live_parity
Revises: 0001_baseline_schema
Create Date: 2026-12-26

Non-destructive, idempotent alignment migration for live PostgreSQL databases
originally created under the retired 0001..0014 chain (stamped to
0001_baseline_schema before running `alembic upgrade head`).

On fresh databases built directly from 0001_baseline_schema (and on SQLite),
every step safely no-ops.
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_align_live_parity"
down_revision = "0001_baseline_schema"
branch_labels = None
depends_on = None


# Canonical (table, column) pairs declared NOT NULL in backend/app/models.py.
# Before applying SET NOT NULL, each pair is verified to contain 0 NULL rows.
_NOT_NULL_TARGETS: tuple[tuple[str, str], ...] = (
    ("audit_logs", "action"),
    ("audit_logs", "created_at"),
    ("audit_logs", "entity"),
    ("audit_logs", "entity_id"),
    ("audit_logs", "payload"),
    ("auth_sessions", "created_at"),
    ("auth_sessions", "expires_at"),
    ("auth_sessions", "user_id"),
    ("businesses", "business_type"),
    ("businesses", "created_at"),
    ("businesses", "is_active"),
    ("businesses", "master_database_name"),
    ("businesses", "name"),
    ("businesses", "owner_email"),
    ("categories", "default_weight_g"),
    ("categories", "default_weight_unit"),
    ("categories", "is_grocery"),
    ("categories", "maximum_weight_g"),
    ("categories", "minimum_weight_g"),
    ("categories", "name"),
    ("categories", "weight_increment_g"),
    ("chatbot_conversations", "created_at"),
    ("chatbot_conversations", "title"),
    ("chatbot_conversations", "updated_at"),
    ("chatbot_messages", "citations"),
    ("chatbot_messages", "content"),
    ("chatbot_messages", "conversation_id"),
    ("chatbot_messages", "created_at"),
    ("chatbot_messages", "role"),
    ("checkout_items", "line_total"),
    ("checkout_items", "product_id"),
    ("checkout_items", "product_name"),
    ("checkout_items", "product_sku"),
    ("checkout_items", "quantity"),
    ("checkout_items", "transaction_id"),
    ("checkout_items", "unit_price"),
    ("checkout_transactions", "created_at"),
    ("checkout_transactions", "customer_name"),
    ("checkout_transactions", "discount"),
    ("checkout_transactions", "invoice_id"),
    ("checkout_transactions", "payment_method"),
    ("checkout_transactions", "payment_status"),
    ("checkout_transactions", "subtotal"),
    ("checkout_transactions", "tax"),
    ("checkout_transactions", "total"),
    ("database_registry", "created_at"),
    ("database_registry", "database_name"),
    ("database_registry", "database_type"),
    ("database_registry", "status"),
    ("expiry_alerts", "created_at"),
    ("expiry_alerts", "expiry_date"),
    ("expiry_alerts", "product_id"),
    ("expiry_alerts", "recommendation"),
    ("expiry_alerts", "severity"),
    ("expiry_alerts", "status"),
    ("expiry_alerts", "updated_at"),
    ("forecasts", "created_at"),
    ("forecasts", "forecast_date"),
    ("forecasts", "horizon_days"),
    ("forecasts", "model_name"),
    ("forecasts", "model_version"),
    ("forecasts", "predicted_quantity"),
    ("forecasts", "product_id"),
    ("forecasts", "updated_at"),
    ("inventory_batches", "created_at"),
    ("inventory_batches", "lot_number"),
    ("inventory_batches", "product_id"),
    ("inventory_batches", "quantity"),
    ("inventory_batches", "received_date"),
    ("inventory_batches", "updated_at"),
    ("inventory_transactions", "created_at"),
    ("inventory_transactions", "note"),
    ("inventory_transactions", "product_id"),
    ("inventory_transactions", "quantity_delta"),
    ("inventory_transactions", "source"),
    ("inventory_transactions", "transaction_type"),
    ("inventory_transactions", "updated_at"),
    ("knowledge_chunks", "content"),
    ("knowledge_chunks", "document_id"),
    ("knowledge_chunks", "metadata_json"),
    ("knowledge_documents", "body"),
    ("knowledge_documents", "created_at"),
    ("knowledge_documents", "title"),
    ("knowledge_documents", "updated_at"),
    ("model_runs", "created_at"),
    ("model_runs", "horizon_days"),
    ("model_runs", "mae"),
    ("model_runs", "mape"),
    ("model_runs", "model_name"),
    ("model_runs", "r2"),
    ("model_runs", "rmse"),
    ("model_runs", "updated_at"),
    ("model_runs", "version"),
    ("owner_email_verifications", "code_hash"),
    ("owner_email_verifications", "email"),
    ("owner_email_verifications", "expires_at"),
    ("products", "category_id"),
    ("products", "created_at"),
    ("products", "current_stock"),
    ("products", "is_weight_based"),
    ("products", "lead_time_days"),
    ("products", "maximum_stock"),
    ("products", "minimum_stock"),
    ("products", "name"),
    ("products", "price"),
    ("products", "reorder_point"),
    ("products", "safety_stock"),
    ("products", "sku"),
    ("products", "status"),
    ("products", "supplier_id"),
    ("products", "target_service_level"),
    ("products", "unit"),
    ("products", "updated_at"),
    ("purchase_order_items", "product_id"),
    ("purchase_order_items", "purchase_order_id"),
    ("purchase_order_items", "quantity"),
    ("purchase_order_items", "received_quantity"),
    ("purchase_order_items", "unit_price"),
    ("purchase_orders", "created_at"),
    ("purchase_orders", "status"),
    ("purchase_orders", "supplier_id"),
    ("purchase_orders", "updated_at"),
    ("reorder_basket_items", "created_at"),
    ("reorder_basket_items", "product_name"),
    ("reorder_basket_items", "purchase_price"),
    ("reorder_basket_items", "reason"),
    ("reorder_basket_items", "received_quantity"),
    ("reorder_basket_items", "selected_quantity"),
    ("reorder_basket_items", "sku"),
    ("reorder_basket_items", "source"),
    ("reorder_basket_items", "status"),
    ("reorder_basket_items", "suggested_quantity"),
    ("reorder_basket_items", "unit"),
    ("reorder_basket_items", "updated_at"),
    ("reorder_recommendations", "created_at"),
    ("reorder_recommendations", "explanation"),
    ("reorder_recommendations", "forecast_demand"),
    ("reorder_recommendations", "product_id"),
    ("reorder_recommendations", "recommended_quantity"),
    ("reorder_recommendations", "status"),
    ("reorder_recommendations", "updated_at"),
    ("roles", "description"),
    ("roles", "name"),
    ("sales", "channel"),
    ("sales", "data_source"),
    ("sales", "date"),
    ("sales", "discount"),
    ("sales", "holiday"),
    ("sales", "location"),
    ("sales", "product_id"),
    ("sales", "promotion"),
    ("sales", "quantity_sold"),
    ("sales", "revenue"),
    ("sales", "unit_price"),
    ("supplier_purchase_items", "line_total"),
    ("supplier_purchase_items", "product_id"),
    ("supplier_purchase_items", "product_name"),
    ("supplier_purchase_items", "purchase_id"),
    ("supplier_purchase_items", "quantity"),
    ("supplier_purchase_items", "unit"),
    ("supplier_purchase_items", "unit_price"),
    ("supplier_purchases", "created_at"),
    ("supplier_purchases", "gst_amount"),
    ("supplier_purchases", "invoice_number"),
    ("supplier_purchases", "payment_status"),
    ("supplier_purchases", "purchase_date"),
    ("supplier_purchases", "source"),
    ("supplier_purchases", "subtotal"),
    ("supplier_purchases", "supplier_id"),
    ("supplier_purchases", "total_amount"),
    ("supplier_purchases", "updated_at"),
    ("suppliers", "created_at"),
    ("suppliers", "email"),
    ("suppliers", "lead_time_days"),
    ("suppliers", "minimum_order_quantity"),
    ("suppliers", "name"),
    ("suppliers", "phone"),
    ("suppliers", "reliability_score"),
    ("suppliers", "updated_at"),
    ("tenant_receipt_import_items", "confidence_level"),
    ("tenant_receipt_import_items", "confidence_score"),
    ("tenant_receipt_import_items", "match_source"),
    ("tenant_receipt_import_items", "quantity"),
    ("tenant_receipt_import_items", "raw_product_name"),
    ("tenant_receipt_import_items", "receipt_import_id"),
    ("tenant_receipt_import_items", "review_status"),
    ("tenant_receipt_import_items", "unit"),
    ("tenant_receipt_imports", "ai_confidence"),
    ("tenant_receipt_imports", "created_at"),
    ("tenant_receipt_imports", "duplicate_warning"),
    ("tenant_receipt_imports", "file_name"),
    ("tenant_receipt_imports", "gst_amount"),
    ("tenant_receipt_imports", "processing_status"),
    ("tenant_receipt_imports", "raw_extraction_json"),
    ("tenant_receipt_imports", "subtotal"),
    ("tenant_receipt_imports", "total_amount"),
    ("tenant_receipt_imports", "updated_at"),
    ("tenant_receipt_imports", "uploaded_by"),
    ("user_permissions", "created_at"),
    ("user_permissions", "permission"),
    ("user_permissions", "user_id"),
    ("users", "created_at"),
    ("users", "email"),
    ("users", "full_name"),
    ("users", "is_active"),
    ("users", "password_hash"),
    ("users", "role"),
    ("users", "updated_at"),
    ("waste_predictions", "calculated_for"),
    ("waste_predictions", "created_at"),
    ("waste_predictions", "estimated_value"),
    ("waste_predictions", "product_id"),
    ("waste_predictions", "recommendation"),
    ("waste_predictions", "risk_level"),
    ("waste_predictions", "units_at_risk"),
    ("waste_predictions", "updated_at"),
)


_CHECK_CONSTRAINTS: tuple[tuple[str, str, str], ...] = (
    (
        "businesses",
        "ck_businesses_supported_type",
        "business_type IN ('medical', 'grocery', 'restaurant', 'food', 'stationery', 'dairy', 'clothing', 'others')",
    ),
    (
        "users",
        "ck_users_supported_role",
        "role IN ('admin', 'business_owner', 'associate')",
    ),
    (
        "database_registry",
        "ck_database_registry_type",
        "database_type IN ('admin', 'master', 'local')",
    ),
    (
        "database_registry",
        "ck_database_registry_status",
        "status IN ('active', 'inactive')",
    ),
    (
        "database_registry",
        "ck_database_registry_scope",
        "(database_type = 'admin' AND business_type IS NULL AND business_id IS NULL) OR "
        "(database_type = 'master' AND business_type IS NOT NULL AND business_id IS NULL) OR "
        "(database_type = 'local' AND business_type IS NOT NULL AND business_id IS NOT NULL)",
    ),
)


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name != "postgresql":
        # Fresh SQLite databases built from 0001_baseline_schema already match models.py.
        return

    # 1. Align database_registry.business_id (integer -> uuid when rows are NULL).
    op.execute(
        sa.text("""
            DO $$
            DECLARE
                col_type text;
                non_null_cnt bigint;
            BEGIN
                SELECT data_type INTO col_type
                FROM information_schema.columns
                WHERE table_schema = current_schema()
                  AND table_name = 'database_registry'
                  AND column_name = 'business_id';

                IF col_type = 'integer' THEN
                    SELECT COUNT(*) INTO non_null_cnt
                    FROM database_registry
                    WHERE business_id IS NOT NULL;

                    IF non_null_cnt > 0 THEN
                        RAISE EXCEPTION
                            'Cannot auto-convert database_registry.business_id from integer to uuid: % non-NULL row(s) exist. Remap manually first.',
                            non_null_cnt;
                    END IF;

                    DROP POLICY IF EXISTS tenant_isolation ON database_registry;
                    DROP INDEX IF EXISTS ix_database_registry_business_id;
                    ALTER TABLE database_registry
                        ALTER COLUMN business_id TYPE uuid USING NULL::uuid;
                    CREATE INDEX IF NOT EXISTS ix_database_registry_business_id
                        ON database_registry (business_id);
                    CREATE POLICY tenant_isolation ON database_registry
                        FOR ALL
                        USING (
                            (business_id::text = NULLIF(current_setting('app.business_id', true), ''))
                            OR (current_setting('app.super_admin', true) = 'true')
                            OR ((left(current_database(), 7) = 'master_') AND (business_id IS NULL))
                        )
                        WITH CHECK (
                            (business_id::text = NULLIF(current_setting('app.business_id', true), ''))
                            OR (current_setting('app.super_admin', true) = 'true')
                            OR ((left(current_database(), 7) = 'master_') AND (business_id IS NULL))
                        );
                END IF;

                IF to_regclass(format('%I.%I', current_schema(), 'database_registry')) IS NOT NULL
                   AND to_regclass(format('%I.%I', current_schema(), 'businesses')) IS NOT NULL
                   AND NOT EXISTS (
                       SELECT 1
                       FROM pg_constraint c
                       JOIN pg_attribute a
                         ON a.attrelid = c.conrelid
                        AND a.attnum = ANY(c.conkey)
                       WHERE c.connamespace = current_schema()::regnamespace
                         AND c.conrelid = to_regclass(format('%I.%I', current_schema(), 'database_registry'))
                         AND c.contype = 'f'
                         AND a.attname = 'business_id'
                   )
                THEN
                    ALTER TABLE database_registry
                        ADD CONSTRAINT fk_database_registry_business_id_businesses
                        FOREIGN KEY (business_id) REFERENCES businesses(id) ON DELETE CASCADE;
                END IF;
            END $$;
        """)
    )

    # 2. Restore missing NOT NULL constraints safely (skip only if NULL rows exist, raising notice).
    pairs_sql = ",\n                    ".join(
        f"('{tbl}', '{col}')" for tbl, col in _NOT_NULL_TARGETS
    )
    op.execute(
        sa.text(f"""
            DO $$
            DECLARE
                rec record;
                null_cnt bigint;
            BEGIN
                FOR rec IN
                    SELECT v.tbl, v.col
                    FROM (VALUES
                    {pairs_sql}
                    ) AS v(tbl, col)
                    JOIN information_schema.columns c
                      ON c.table_schema = current_schema()
                     AND c.table_name = v.tbl
                     AND c.column_name = v.col
                    WHERE c.is_nullable = 'YES'
                LOOP
                    EXECUTE format(
                        'SELECT COUNT(*) FROM %I.%I WHERE %I IS NULL',
                        current_schema(), rec.tbl, rec.col
                    ) INTO null_cnt;

                    IF null_cnt = 0 THEN
                        EXECUTE format(
                            'ALTER TABLE %I.%I ALTER COLUMN %I SET NOT NULL',
                            current_schema(), rec.tbl, rec.col
                        );
                    ELSE
                        RAISE EXCEPTION
                            'Cannot set NOT NULL on %.%: % NULL row(s) exist. Backfill data first.',
                            rec.tbl, rec.col, null_cnt;
                    END IF;
                END LOOP;
            END $$;
        """)
    )

    # 3. Ensure all canonical CHECK constraints exist (idempotent).
    for tbl, name, expr in _CHECK_CONSTRAINTS:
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

    # 4. Ensure public.users RLS is split (SELECT allows app.auth_email; writes require tenant/super_admin).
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
                            business_id::text = NULLIF(current_setting('app.business_id', true), '')
                            OR current_setting('app.super_admin', true) = 'true'
                            OR email = NULLIF(current_setting('app.auth_email', true), '')
                        );

                    CREATE POLICY tenant_users_insert ON users
                        FOR INSERT
                        WITH CHECK (
                            business_id::text = NULLIF(current_setting('app.business_id', true), '')
                            OR current_setting('app.super_admin', true) = 'true'
                        );

                    CREATE POLICY tenant_users_update ON users
                        FOR UPDATE
                        USING (
                            business_id::text = NULLIF(current_setting('app.business_id', true), '')
                            OR current_setting('app.super_admin', true) = 'true'
                        )
                        WITH CHECK (
                            business_id::text = NULLIF(current_setting('app.business_id', true), '')
                            OR current_setting('app.super_admin', true) = 'true'
                        );

                    CREATE POLICY tenant_users_delete ON users
                        FOR DELETE
                        USING (
                            business_id::text = NULLIF(current_setting('app.business_id', true), '')
                            OR current_setting('app.super_admin', true) = 'true'
                        );
                END IF;
            END $$;
        """)
    )


def downgrade() -> None:
    raise RuntimeError(
        "Parity alignment strengthens NOT NULL, UUID typing, CHECK constraints, and split users RLS. "
        "Back up and review before designing any rollback."
    )
