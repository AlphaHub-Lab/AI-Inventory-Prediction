"""Frozen baseline schema matching backend/app/models.py and hardened PG security.

Revision ID: 0001_baseline_schema
Revises:
Create Date: 2026-12-25

Replaces the superseded 0001..0015 migration chain with a single explicit,
frozen Alembic baseline (no Base.metadata.create_all()).

Existing live databases already migrated through 0014/0015 should be
verified for schema parity and stamped instead of re-running DDL:
    alembic stamp 0001_baseline_schema
"""

import os
import re

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

revision = "0001_baseline_schema"
down_revision = None
branch_labels = None
depends_on = None

_SAFE_ROLE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Frozen deterministic IDs for the three canonical application roles.
_ROLE_SEEDS = (
    ("00000000-0000-4000-8000-000000000001", "admin", "Administrator application role"),
    ("00000000-0000-4000-8000-000000000002", "business_owner", "Business Owner application role"),
    ("00000000-0000-4000-8000-000000000003", "associate", "Associate application role"),
)

_REGISTRY_SEEDS = (
    ("admin_db", "admin", None, "active"),
    ("master_medical", "master", "medical", "active"),
    ("master_grocery", "master", "grocery", "active"),
    ("master_restaurant", "master", "restaurant", "active"),
    ("master_stationery", "master", "stationery", "active"),
    ("master_dairy", "master", "dairy", "active"),
)

# Tables introduced after 0009 that must never match the master_* catalog clause.
_STRICT_TENANT_ONLY_TABLES = (
    "supplier_purchases",
    "supplier_purchase_items",
    "tenant_receipt_imports",
    "tenant_receipt_import_items",
    "reorder_basket_items",
)


class _FrozenUniversalId(sa.TypeDecorator):
    """Frozen snapshot of app.models.UniversalId: UUID on PG, VARCHAR(64) on SQLite."""

    impl = sa.String
    cache_ok = True

    def load_dialect_impl(self, dialect):
        if dialect.name == "postgresql":
            return dialect.type_descriptor(PG_UUID(as_uuid=False))
        return dialect.type_descriptor(sa.String(64))


def _uid() -> _FrozenUniversalId:
    return _FrozenUniversalId()


def _ts_col(name: str) -> sa.Column:
    return sa.Column(
        name,
        sa.DateTime(),
        nullable=False,
        server_default=sa.text("CURRENT_TIMESTAMP"),
    )


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    is_sqlite = bind.dialect.name == "sqlite"

    # ------------------------------------------------------------------
    # 1. Core tenancy, identity, registry, and authentication tables
    # ------------------------------------------------------------------
    op.create_table(
        "businesses",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(180), nullable=False),
        sa.Column("business_type", sa.String(30), nullable=False, server_default="grocery"),
        sa.Column("master_database_name", sa.String(63), nullable=False, server_default="master_grocery"),
        sa.Column("local_database_name", sa.String(63), nullable=True),
        sa.Column("owner_email", sa.String(255), nullable=False),
        sa.Column("owner_phone", sa.String(40), nullable=True),
        sa.Column("owner_personal_email", sa.String(255), nullable=True),
        sa.Column("phone", sa.String(40), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _ts_col("created_at"),
        sa.UniqueConstraint("local_database_name", name="uq_business_local_database_name"),
        sa.CheckConstraint(
            "business_type IN ('medical', 'grocery', 'restaurant', 'food', "
            "'stationery', 'dairy', 'clothing', 'others')",
            name="ck_businesses_supported_type",
        ),
    )
    op.create_index("ix_businesses_name", "businesses", ["name"])
    op.create_index("ix_businesses_business_type", "businesses", ["business_type"])
    op.create_index("ix_businesses_owner_email", "businesses", ["owner_email"], unique=True)

    op.create_table(
        "database_registry",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True, nullable=False),
        sa.Column("database_name", sa.String(63), nullable=False),
        sa.Column("database_type", sa.String(16), nullable=False),
        sa.Column("business_type", sa.String(30), nullable=True),
        sa.Column(
            "business_id",
            _uid(),
            sa.ForeignKey("businesses.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("status", sa.String(16), nullable=False, server_default="active"),
        _ts_col("created_at"),
        sa.CheckConstraint(
            "database_type IN ('admin', 'master', 'local')",
            name="ck_database_registry_type",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'inactive')",
            name="ck_database_registry_status",
        ),
        sa.CheckConstraint(
            "(database_type = 'admin' AND business_type IS NULL AND business_id IS NULL) OR "
            "(database_type = 'master' AND business_type IS NOT NULL AND business_id IS NULL) OR "
            "(database_type = 'local' AND business_type IS NOT NULL AND business_id IS NOT NULL)",
            name="ck_database_registry_scope",
        ),
    )
    op.create_index("ix_database_registry_database_name", "database_registry", ["database_name"], unique=True)
    op.create_index("ix_database_registry_database_type", "database_registry", ["database_type"])
    op.create_index("ix_database_registry_business_id", "database_registry", ["business_id"])

    op.create_table(
        "roles",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("name", sa.String(40), nullable=False),
        sa.Column("description", sa.String(250), nullable=False, server_default=""),
    )
    op.create_index("ix_roles_name", "roles", ["name"], unique=True)

    op.create_table(
        "users",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("full_name", sa.String(120), nullable=False),
        sa.Column("password_hash", sa.String(255), nullable=False),
        sa.Column("role", sa.String(40), nullable=False, server_default="associate"),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        _ts_col("created_at"),
        _ts_col("updated_at"),
        sa.CheckConstraint(
            "role IN ('admin', 'business_owner', 'associate')",
            name="ck_users_supported_role",
        ),
    )
    op.create_index("ix_users_business_id", "users", ["business_id"])
    op.create_index("ix_users_email", "users", ["email"], unique=True)
    op.create_index("ix_users_role", "users", ["role"])

    op.create_table(
        "user_permissions",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("user_id", _uid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("permission", sa.String(80), nullable=False),
        sa.Column("granted_by", _uid(), sa.ForeignKey("users.id"), nullable=True),
        _ts_col("created_at"),
        sa.UniqueConstraint("user_id", "permission", name="uq_user_permission"),
    )
    op.create_index("ix_user_permissions_user_id", "user_permissions", ["user_id"])
    op.create_index("ix_user_permissions_permission", "user_permissions", ["permission"])

    op.create_table(
        "auth_sessions",
        sa.Column("id", sa.String(64), primary_key=True, nullable=False),
        sa.Column("user_id", _uid(), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        _ts_col("created_at"),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("revoked_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_auth_sessions_user_id", "auth_sessions", ["user_id"])
    op.create_index("ix_auth_sessions_expires_at", "auth_sessions", ["expires_at"])

    op.create_table(
        "owner_email_verifications",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("code_hash", sa.String(64), nullable=False),
        sa.Column("expires_at", sa.DateTime(), nullable=False),
        sa.Column("verified_at", sa.DateTime(), nullable=True),
        sa.Column("consumed_at", sa.DateTime(), nullable=True),
    )
    op.create_index("ix_owner_email_verifications_email", "owner_email_verifications", ["email"])
    op.create_index("ix_owner_email_verifications_expires_at", "owner_email_verifications", ["expires_at"])

    # ------------------------------------------------------------------
    # 2. Catalog, inventory, sales, and checkout tables
    # ------------------------------------------------------------------
    op.create_table(
        "categories",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("is_grocery", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("default_weight_unit", sa.String(2), nullable=False, server_default="kg"),
        sa.Column("default_weight_g", sa.Integer(), nullable=False, server_default="1000"),
        sa.Column("weight_increment_g", sa.Integer(), nullable=False, server_default="500"),
        sa.Column("minimum_weight_g", sa.Integer(), nullable=False, server_default="100"),
        sa.Column("maximum_weight_g", sa.Integer(), nullable=False, server_default="100000"),
        sa.UniqueConstraint("business_id", "name", name="uq_category_business_name"),
    )
    op.create_index("ix_categories_business_id", "categories", ["business_id"])
    op.create_index("ix_categories_name", "categories", ["name"])

    op.create_table(
        "suppliers",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("name", sa.String(150), nullable=False),
        sa.Column("email", sa.String(255), nullable=False, server_default=""),
        sa.Column("phone", sa.String(40), nullable=False, server_default=""),
        sa.Column("gstin", sa.String(20), nullable=True),
        sa.Column("lead_time_days", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("minimum_order_quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("reliability_score", sa.Float(), nullable=False, server_default="0.9"),
        _ts_col("created_at"),
        _ts_col("updated_at"),
        sa.UniqueConstraint("business_id", "name", name="uq_supplier_business_name"),
    )
    op.create_index("ix_suppliers_business_id", "suppliers", ["business_id"])
    op.create_index("ix_suppliers_name", "suppliers", ["name"])

    op.create_table(
        "products",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("sku", sa.String(50), nullable=False),
        sa.Column("name", sa.String(180), nullable=False),
        sa.Column("brand", sa.String(120), nullable=True),
        sa.Column("subcategory", sa.String(120), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("category_id", sa.Integer(), sa.ForeignKey("categories.id"), nullable=False),
        sa.Column("unit", sa.String(30), nullable=False, server_default="unit"),
        sa.Column("price", sa.Numeric(12, 2), nullable=False),
        sa.Column("purchase_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("mrp", sa.Numeric(12, 2), nullable=True),
        sa.Column("gst_percentage", sa.Numeric(5, 2), nullable=True),
        sa.Column("barcode", sa.String(100), nullable=True),
        sa.Column("master_product_id", sa.String(100), nullable=True),
        sa.Column("pack_size", sa.String(80), nullable=True),
        sa.Column("size", sa.String(50), nullable=True),
        sa.Column("color", sa.String(50), nullable=True),
        sa.Column("style", sa.String(80), nullable=True),
        sa.Column("variant_name", sa.String(150), nullable=True),
        sa.Column("supplier_id", _uid(), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("manufacturing_date", sa.Date(), nullable=True),
        sa.Column("expiry_date", sa.Date(), nullable=True),
        sa.Column("current_stock", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("minimum_stock", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("maximum_stock", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("reorder_point", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("safety_stock", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("target_service_level", sa.Float(), nullable=False, server_default="0.95"),
        sa.Column("lead_time_days", sa.Integer(), nullable=False, server_default="3"),
        sa.Column("status", sa.String(30), nullable=False, server_default="active"),
        sa.Column("is_weight_based", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("weight_unit", sa.String(2), nullable=True),
        sa.Column("default_weight_g", sa.Integer(), nullable=True),
        sa.Column("weight_increment_g", sa.Integer(), nullable=True),
        sa.Column("minimum_weight_g", sa.Integer(), nullable=True),
        sa.Column("maximum_weight_g", sa.Integer(), nullable=True),
        sa.Column("weight_stock_g", sa.Integer(), nullable=True),
        _ts_col("created_at"),
        _ts_col("updated_at"),
        sa.UniqueConstraint("business_id", "sku", name="uq_product_business_sku"),
        sa.CheckConstraint(
            "target_service_level >= 0.5 AND target_service_level <= 0.999",
            name="ck_products_target_service_level",
        ),
    )
    op.create_index("ix_products_business_id", "products", ["business_id"])
    op.create_index("ix_products_sku", "products", ["sku"])
    op.create_index("ix_products_name", "products", ["name"])
    op.create_index("ix_products_barcode", "products", ["barcode"])

    op.create_table(
        "inventory_batches",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id", ondelete="CASCADE"), nullable=False),
        sa.Column("lot_number", sa.String(80), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("received_date", sa.Date(), nullable=False),
        sa.Column("expiry_date", sa.Date(), nullable=True),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_inventory_batches_business_id", "inventory_batches", ["business_id"])
    op.create_index("ix_inventory_batches_lot_number", "inventory_batches", ["lot_number"])

    op.create_table(
        "inventory_transactions",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("quantity_delta", sa.Integer(), nullable=False),
        sa.Column("stock_before", sa.Integer(), nullable=True),
        sa.Column("stock_after", sa.Integer(), nullable=True),
        sa.Column("weight_delta_g", sa.Integer(), nullable=True),
        sa.Column("weight_before_g", sa.Integer(), nullable=True),
        sa.Column("weight_after_g", sa.Integer(), nullable=True),
        sa.Column("transaction_type", sa.String(30), nullable=False),
        sa.Column("source", sa.String(30), nullable=False, server_default="legacy"),
        sa.Column("reference_id", sa.String(100), nullable=True),
        sa.Column("note", sa.String(500), nullable=False, server_default=""),
        sa.Column("user_id", _uid(), sa.ForeignKey("users.id"), nullable=True),
        _ts_col("created_at"),
        _ts_col("updated_at"),
        sa.CheckConstraint(
            "(stock_before IS NULL AND stock_after IS NULL) OR "
            "(stock_before IS NOT NULL AND stock_after IS NOT NULL AND stock_before >= 0 AND "
            "stock_after >= 0 AND stock_after - stock_before = quantity_delta)",
            name="ck_inventory_stock_snapshot_consistent",
        ),
        sa.CheckConstraint(
            "(weight_before_g IS NULL AND weight_after_g IS NULL) OR "
            "(weight_before_g IS NOT NULL AND weight_after_g IS NOT NULL AND weight_before_g >= 0 AND "
            "weight_after_g >= 0 AND weight_delta_g IS NOT NULL AND "
            "weight_after_g - weight_before_g = weight_delta_g)",
            name="ck_inventory_weight_snapshot_consistent",
        ),
    )
    op.create_index("ix_inventory_transactions_business_id", "inventory_transactions", ["business_id"])
    op.create_index("ix_inventory_transactions_product_id", "inventory_transactions", ["product_id"])
    op.create_index(
        "ix_inventory_movements_business_product_time",
        "inventory_transactions",
        ["business_id", "product_id", "created_at"],
    )

    op.create_table(
        "sales",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("date", sa.Date(), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("quantity_sold", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("discount", sa.Float(), nullable=False, server_default="0"),
        sa.Column("promotion", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("holiday", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("channel", sa.String(40), nullable=False, server_default="store"),
        sa.Column("location", sa.String(100), nullable=False, server_default="Main Store"),
        sa.Column("revenue", sa.Numeric(12, 2), nullable=False),
        sa.Column("data_source", sa.String(30), nullable=False, server_default="legacy"),
    )
    op.create_index("ix_sales_business_id", "sales", ["business_id"])
    op.create_index("ix_sales_date", "sales", ["date"])
    op.create_index("ix_sales_product_id", "sales", ["product_id"])
    op.create_index("ix_sales_business_product_day", "sales", ["business_id", "product_id", "date"])

    op.create_table(
        "checkout_transactions",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("invoice_id", sa.String(40), nullable=False),
        sa.Column("customer_name", sa.String(180), nullable=False, server_default="Walk-in Customer"),
        sa.Column("customer_phone", sa.String(40), nullable=True),
        sa.Column("customer_id", sa.String(80), nullable=True),
        sa.Column("customer_prescribed_by", sa.String(180), nullable=True),
        sa.Column("customer_address", sa.Text(), nullable=True),
        sa.Column("subtotal", sa.Numeric(12, 2), nullable=False),
        sa.Column("discount", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("tax", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("total", sa.Numeric(12, 2), nullable=False),
        sa.Column("payment_method", sa.String(20), nullable=False),
        sa.Column("payment_status", sa.String(20), nullable=False, server_default="PAID"),
        _ts_col("created_at"),
    )
    op.create_index("ix_checkout_transactions_business_id", "checkout_transactions", ["business_id"])
    op.create_index("ix_checkout_transactions_invoice_id", "checkout_transactions", ["invoice_id"], unique=True)

    op.create_table(
        "checkout_items",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("transaction_id", sa.Integer(), sa.ForeignKey("checkout_transactions.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("product_name", sa.String(180), nullable=False),
        sa.Column("product_sku", sa.String(50), nullable=False, server_default=""),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("line_total", sa.Numeric(12, 2), nullable=False),
        sa.Column("selected_weight_g", sa.Integer(), nullable=True),
        sa.Column("weight_unit", sa.String(2), nullable=True),
    )
    op.create_index("ix_checkout_items_business_id", "checkout_items", ["business_id"])
    op.create_index("ix_checkout_items_transaction_id", "checkout_items", ["transaction_id"])

    # ------------------------------------------------------------------
    # 3. Forecasting, alerts, replenishment, purchases, and receipts
    # ------------------------------------------------------------------
    op.create_table(
        "forecasts",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("forecast_date", sa.Date(), nullable=False),
        sa.Column("predicted_quantity", sa.Float(), nullable=False),
        sa.Column("model_name", sa.String(80), nullable=False),
        sa.Column("model_version", sa.String(40), nullable=False, server_default="baseline-v1"),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        _ts_col("created_at"),
        _ts_col("updated_at"),
        sa.UniqueConstraint("product_id", "forecast_date", "model_name", name="uq_forecast"),
    )
    op.create_index("ix_forecasts_business_id", "forecasts", ["business_id"])
    op.create_index("ix_forecasts_product_id", "forecasts", ["product_id"])
    op.create_index("ix_forecasts_forecast_date", "forecasts", ["forecast_date"])

    op.create_table(
        "waste_predictions",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("risk_level", sa.String(12), nullable=False),
        sa.Column("units_at_risk", sa.Integer(), nullable=False),
        sa.Column("estimated_value", sa.Numeric(12, 2), nullable=False),
        sa.Column("recommendation", sa.String(500), nullable=False),
        sa.Column("calculated_for", sa.Date(), nullable=False),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_waste_predictions_business_id", "waste_predictions", ["business_id"])
    op.create_index("ix_waste_predictions_product_id", "waste_predictions", ["product_id"])

    op.create_table(
        "expiry_alerts",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("severity", sa.String(20), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="open"),
        sa.Column("expiry_date", sa.Date(), nullable=False),
        sa.Column("recommendation", sa.String(400), nullable=False),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_expiry_alerts_business_id", "expiry_alerts", ["business_id"])
    op.create_index("ix_expiry_alerts_product_id", "expiry_alerts", ["product_id"])

    op.create_table(
        "reorder_recommendations",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("forecast_demand", sa.Integer(), nullable=False),
        sa.Column("recommended_quantity", sa.Integer(), nullable=False),
        sa.Column("explanation", sa.String(600), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_reorder_recommendations_business_id", "reorder_recommendations", ["business_id"])
    op.create_index("ix_reorder_recommendations_product_id", "reorder_recommendations", ["product_id"])

    op.create_table(
        "reorder_basket_items",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=True),
        sa.Column("supplier_id", _uid(), sa.ForeignKey("suppliers.id"), nullable=True),
        sa.Column("product_name", sa.String(180), nullable=False),
        sa.Column("sku", sa.String(50), nullable=False, server_default=""),
        sa.Column("barcode", sa.String(100), nullable=True),
        sa.Column("unit", sa.String(30), nullable=False, server_default="unit"),
        sa.Column("suggested_quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("selected_quantity", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("received_quantity", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("purchase_price", sa.Numeric(12, 2), nullable=False, server_default="0"),
        sa.Column("source", sa.String(40), nullable=False, server_default="manual"),
        sa.Column("reason", sa.String(300), nullable=False, server_default="Manual replenishment"),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="pending"),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_reorder_basket_items_business_id", "reorder_basket_items", ["business_id"])
    op.create_index("ix_reorder_basket_business_status", "reorder_basket_items", ["business_id", "status"])
    op.create_index("ix_reorder_basket_product", "reorder_basket_items", ["business_id", "product_id"])

    op.create_table(
        "purchase_orders",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("supplier_id", _uid(), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("status", sa.String(20), nullable=False, server_default="draft"),
        sa.Column("expected_delivery", sa.Date(), nullable=True),
        sa.Column("created_by", _uid(), sa.ForeignKey("users.id"), nullable=True),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_purchase_orders_business_id", "purchase_orders", ["business_id"])

    op.create_table(
        "purchase_order_items",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("purchase_order_id", _uid(), sa.ForeignKey("purchase_orders.id"), nullable=False),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("quantity", sa.Integer(), nullable=False),
        sa.Column("received_quantity", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
    )
    op.create_index("ix_purchase_order_items_business_id", "purchase_order_items", ["business_id"])

    op.create_table(
        "supplier_purchases",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("supplier_id", _uid(), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("invoice_number", sa.String(100), nullable=False),
        sa.Column("purchase_date", sa.Date(), nullable=False),
        sa.Column("subtotal", sa.Numeric(14, 2), nullable=False),
        sa.Column("gst_amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("payment_status", sa.String(30), nullable=False, server_default="PAID"),
        sa.Column("source", sa.String(30), nullable=False, server_default="receipt_ai"),
        _ts_col("created_at"),
        _ts_col("updated_at"),
        sa.UniqueConstraint(
            "business_id",
            "supplier_id",
            "invoice_number",
            name="uq_purchase_business_invoice",
        ),
    )
    op.create_index("ix_supplier_purchases_business_id", "supplier_purchases", ["business_id"])

    op.create_table(
        "supplier_purchase_items",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column(
            "purchase_id",
            sa.Integer(),
            sa.ForeignKey("supplier_purchases.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=False),
        sa.Column("product_name", sa.String(180), nullable=False),
        sa.Column("quantity", sa.Numeric(12, 3), nullable=False),
        sa.Column("unit", sa.String(30), nullable=False, server_default="unit"),
        sa.Column("unit_price", sa.Numeric(12, 2), nullable=False),
        sa.Column("mrp", sa.Numeric(12, 2), nullable=True),
        sa.Column("gst_percentage", sa.Numeric(5, 2), nullable=True),
        sa.Column("line_total", sa.Numeric(14, 2), nullable=False),
        sa.Column("batch_number", sa.String(80), nullable=True),
        sa.Column("expiry_date", sa.Date(), nullable=True),
    )
    op.create_index("ix_supplier_purchase_items_business_id", "supplier_purchase_items", ["business_id"])

    op.create_table(
        "tenant_receipt_imports",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("file_hash", sa.String(64), nullable=True),
        sa.Column("duplicate_warning", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("uploaded_by", sa.String(255), nullable=False),
        sa.Column("supplier_id", _uid(), sa.ForeignKey("suppliers.id"), nullable=True),
        sa.Column("supplier_name_extracted", sa.String(255), nullable=True),
        sa.Column("invoice_number", sa.String(100), nullable=True),
        sa.Column("invoice_date", sa.Date(), nullable=True),
        sa.Column("processing_status", sa.String(50), nullable=False, server_default="review_required"),
        sa.Column("subtotal", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("gst_amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("ai_confidence", sa.Numeric(5, 2), nullable=False, server_default="0"),
        sa.Column("raw_extraction_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        sa.Column("confirmed_at", sa.DateTime(), nullable=True),
        sa.Column("confirmed_by", sa.String(255), nullable=True),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_tenant_receipt_imports_business_id", "tenant_receipt_imports", ["business_id"])
    op.create_index("ix_tenant_receipt_imports_file_hash", "tenant_receipt_imports", ["file_hash"])

    op.create_table(
        "tenant_receipt_import_items",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column(
            "receipt_import_id",
            sa.Integer(),
            sa.ForeignKey("tenant_receipt_imports.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("raw_product_name", sa.String(255), nullable=False),
        sa.Column(
            "matched_product_id",
            sa.Integer(),
            sa.ForeignKey("products.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("match_source", sa.String(50), nullable=False, server_default="new_unmatched"),
        sa.Column("master_product_id", sa.String(100), nullable=True),
        sa.Column("quantity", sa.Numeric(12, 3), nullable=False, server_default="1"),
        sa.Column("unit", sa.String(30), nullable=False, server_default="unit"),
        sa.Column("barcode", sa.String(100), nullable=True),
        sa.Column("serial_number", sa.String(100), nullable=True),
        sa.Column("size", sa.String(50), nullable=True),
        sa.Column("color", sa.String(50), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("mrp", sa.Numeric(12, 2), nullable=True),
        sa.Column("purchase_price", sa.Numeric(12, 2), nullable=True),
        sa.Column("gst_percentage", sa.Numeric(5, 2), nullable=True),
        sa.Column("batch_number", sa.String(80), nullable=True),
        sa.Column("expiry_date", sa.Date(), nullable=True),
        sa.Column("confidence_score", sa.Numeric(5, 2), nullable=False, server_default="0"),
        sa.Column("confidence_level", sa.String(50), nullable=False, server_default="UNKNOWN"),
        sa.Column("review_status", sa.String(50), nullable=False, server_default="pending"),
        sa.Column("edited_by", sa.String(255), nullable=True),
    )
    op.create_index("ix_tenant_receipt_import_items_business_id", "tenant_receipt_import_items", ["business_id"])
    op.create_index(
        "ix_tenant_receipt_import_items_receipt_import_id",
        "tenant_receipt_import_items",
        ["receipt_import_id"],
    )

    # ------------------------------------------------------------------
    # 4. Knowledge base, chatbot, ML tracking, and audit tables
    # ------------------------------------------------------------------
    op.create_table(
        "knowledge_documents",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("title", sa.String(180), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_knowledge_documents_business_id", "knowledge_documents", ["business_id"])

    op.create_table(
        "knowledge_chunks",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("knowledge_documents.id"), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("metadata_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
    )
    op.create_index("ix_knowledge_chunks_business_id", "knowledge_chunks", ["business_id"])

    op.create_table(
        "chatbot_conversations",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("user_id", _uid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("title", sa.String(150), nullable=False, server_default="New conversation"),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_chatbot_conversations_business_id", "chatbot_conversations", ["business_id"])

    op.create_table(
        "chatbot_messages",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("conversation_id", sa.Integer(), sa.ForeignKey("chatbot_conversations.id"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("intent", sa.String(50), nullable=True),
        sa.Column("citations", sa.JSON(), nullable=False, server_default=sa.text("'[]'")),
        _ts_col("created_at"),
    )
    op.create_index("ix_chatbot_messages_business_id", "chatbot_messages", ["business_id"])

    op.create_table(
        "model_runs",
        sa.Column("id", sa.Integer(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("model_name", sa.String(100), nullable=False),
        sa.Column("version", sa.String(50), nullable=False),
        sa.Column("train_start", sa.Date(), nullable=True),
        sa.Column("train_end", sa.Date(), nullable=True),
        sa.Column("mae", sa.Float(), nullable=False),
        sa.Column("rmse", sa.Float(), nullable=False),
        sa.Column("mape", sa.Float(), nullable=False),
        sa.Column("r2", sa.Float(), nullable=False),
        sa.Column("horizon_days", sa.Integer(), nullable=False),
        _ts_col("created_at"),
        _ts_col("updated_at"),
    )
    op.create_index("ix_model_runs_business_id", "model_runs", ["business_id"])

    op.create_table(
        "audit_logs",
        sa.Column("id", _uid(), primary_key=True, nullable=False),
        sa.Column("business_id", _uid(), sa.ForeignKey("businesses.id"), nullable=True),
        sa.Column("user_id", _uid(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("entity", sa.String(100), nullable=False),
        sa.Column("entity_id", sa.String(100), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False, server_default=sa.text("'{}'")),
        _ts_col("created_at"),
    )
    op.create_index("ix_audit_logs_business_id", "audit_logs", ["business_id"])

    # ------------------------------------------------------------------
    # 5. Idempotent reference seeds (executed before FORCE ROW LEVEL SECURITY)
    # ------------------------------------------------------------------
    if is_pg:
        for role_id, role_name, role_desc in _ROLE_SEEDS:
            op.execute(
                sa.text(
                    "INSERT INTO roles (id, name, description) "
                    f"VALUES ('{role_id}', '{role_name}', '{role_desc}') "
                    "ON CONFLICT (name) DO NOTHING"
                )
            )
        for dbname, dbtype, btype, status in _REGISTRY_SEEDS:
            btype_sql = "NULL" if btype is None else f"'{btype}'"
            op.execute(
                sa.text(
                    "INSERT INTO database_registry (database_name, database_type, business_type, status) "
                    f"VALUES ('{dbname}', '{dbtype}', {btype_sql}, '{status}') "
                    "ON CONFLICT (database_name) DO NOTHING"
                )
            )
    elif is_sqlite:
        for role_id, role_name, role_desc in _ROLE_SEEDS:
            op.execute(
                sa.text(
                    "INSERT OR IGNORE INTO roles (id, name, description) "
                    f"VALUES ('{role_id}', '{role_name}', '{role_desc}')"
                )
            )
        for dbname, dbtype, btype, status in _REGISTRY_SEEDS:
            btype_sql = "NULL" if btype is None else f"'{btype}'"
            op.execute(
                sa.text(
                    "INSERT OR IGNORE INTO database_registry (database_name, database_type, business_type, status) "
                    f"VALUES ('{dbname}', '{dbtype}', {btype_sql}, '{status}')"
                )
            )

    # ------------------------------------------------------------------
    # 6. PostgreSQL-only RLS, role hardening, grants, and FK indexes
    # ------------------------------------------------------------------
    if is_pg:
        strict_tables_sql = ", ".join(f"'{t}'" for t in _STRICT_TENANT_ONLY_TABLES)

        # 6a. Enable + FORCE RLS on all tenant-scoped tables and businesses.
        #     users uses split SELECT (allows app.auth_email for login) vs write policies.
        op.execute(
            sa.text(f"""
                DO $$
                DECLARE
                    target record;
                    tenant_policy text;
                    tbl text;
                BEGIN
                    FOR target IN
                        SELECT table_name
                        FROM information_schema.columns
                        WHERE table_schema = current_schema()
                          AND column_name = 'business_id'
                          AND table_name <> 'users'
                    LOOP
                        IF target.table_name = ANY (ARRAY[{strict_tables_sql}]) THEN
                            tenant_policy :=
                                'business_id::text = NULLIF(current_setting(''app.business_id'', true), '''') '
                                'OR current_setting(''app.super_admin'', true) = ''true''';
                        ELSE
                            tenant_policy :=
                                'business_id::text = NULLIF(current_setting(''app.business_id'', true), '''') '
                                'OR current_setting(''app.super_admin'', true) = ''true'' '
                                'OR (left(current_database(), 7) = ''master_'' AND business_id IS NULL)';
                        END IF;
                        EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', target.table_name);
                        EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', target.table_name);
                        EXECUTE format('DROP POLICY IF EXISTS tenant_isolation ON %I', target.table_name);
                        EXECUTE format(
                            'CREATE POLICY tenant_isolation ON %I USING (%s) WITH CHECK (%s)',
                            target.table_name, tenant_policy, tenant_policy
                        );
                    END LOOP;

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

                    IF to_regclass(format('%I.%I', current_schema(), 'businesses')) IS NOT NULL THEN
                        ALTER TABLE businesses ENABLE ROW LEVEL SECURITY;
                        ALTER TABLE businesses FORCE ROW LEVEL SECURITY;
                        DROP POLICY IF EXISTS tenant_business_lookup ON businesses;
                        CREATE POLICY tenant_business_lookup ON businesses
                            USING (
                                id::text = NULLIF(current_setting('app.business_id', true), '')
                                OR current_setting('app.super_admin', true) = 'true'
                                OR id::text IN (
                                    SELECT business_id::text FROM users
                                    WHERE email = NULLIF(current_setting('app.auth_email', true), '')
                                      AND business_id IS NOT NULL
                                )
                            )
                            WITH CHECK (current_setting('app.super_admin', true) = 'true');
                    END IF;

                    FOREACH tbl IN ARRAY ARRAY['audit_log', 'store_memberships', 'stores'] LOOP
                        IF to_regclass(format('%I.%I', current_schema(), tbl)) IS NOT NULL THEN
                            EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', tbl);
                            EXECUTE format('ALTER TABLE %I FORCE ROW LEVEL SECURITY', tbl);
                        END IF;
                    END LOOP;
                END $$;
            """)
        )

        # 6b. Revoke direct Data API access from Supabase anon/authenticated roles if present.
        op.execute(
            sa.text("""
                DO $$
                DECLARE
                    api_role text;
                BEGIN
                    IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'public') THEN
                        RETURN;
                    END IF;
                    FOREACH api_role IN ARRAY ARRAY['anon', 'authenticated'] LOOP
                        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = api_role) THEN
                            EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA public FROM %I', api_role);
                            EXECUTE format('REVOKE ALL ON ALL SEQUENCES IN SCHEMA public FROM %I', api_role);
                            EXECUTE format('REVOKE ALL ON ALL FUNCTIONS IN SCHEMA public FROM %I', api_role);
                            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON TABLES FROM %I', api_role);
                            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON SEQUENCES FROM %I', api_role);
                            EXECUTE format('ALTER DEFAULT PRIVILEGES IN SCHEMA public REVOKE ALL ON FUNCTIONS FROM %I', api_role);
                        END IF;
                    END LOOP;
                END $$;
            """)
        )

        # 6c. Grant least-privilege schema-qualified CRUD + sequences to RUNTIME_DB_ROLE
        #     (excluding alembic_version). Existence check stays inside PL/pgSQL so offline
        #     --sql generation emits the grant block cleanly.
        runtime_role = os.getenv("RUNTIME_DB_ROLE", "stockwise_app").strip()
        if runtime_role and _SAFE_ROLE_RE.fullmatch(runtime_role):
            op.execute(
                sa.text(f"""
                    DO $$
                    DECLARE
                        rec record;
                        runtime_role text := '{runtime_role}';
                    BEGIN
                        IF NOT EXISTS (SELECT 1 FROM pg_namespace WHERE nspname = 'public') THEN
                            RETURN;
                        END IF;
                        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = runtime_role) THEN
                            RETURN;
                        END IF;
                        EXECUTE format('GRANT USAGE ON SCHEMA public TO %I', runtime_role);
                        FOR rec IN
                            SELECT schemaname, tablename
                            FROM pg_tables
                            WHERE schemaname = 'public' AND tablename <> 'alembic_version'
                        LOOP
                            EXECUTE format(
                                'GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE %I.%I TO %I',
                                rec.schemaname, rec.tablename, runtime_role
                            );
                        END LOOP;
                        FOR rec IN
                            SELECT schemaname, sequencename
                            FROM pg_sequences
                            WHERE schemaname = 'public'
                        LOOP
                            EXECUTE format(
                                'GRANT USAGE, SELECT ON SEQUENCE %I.%I TO %I',
                                rec.schemaname, rec.sequencename, runtime_role
                            );
                        END LOOP;
                        EXECUTE format(
                            'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I',
                            runtime_role
                        );
                        EXECUTE format(
                            'ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT USAGE, SELECT ON SEQUENCES TO %I',
                            runtime_role
                        );
                    END $$;
                """)
            )

        # 6d. Dynamically add covering B-tree indexes for any unindexed FK columns in public.
        op.execute(
            sa.text("""
                DO $$
                DECLARE
                    fk record;
                    col_names text;
                    col_sql text;
                    idx_name text;
                    has_idx boolean;
                BEGIN
                    FOR fk IN
                        SELECT
                            c.oid,
                            c.conrelid,
                            cls.relname AS table_name,
                            c.conkey
                        FROM pg_constraint c
                        JOIN pg_class cls ON cls.oid = c.conrelid
                        JOIN pg_namespace ns ON ns.oid = cls.relnamespace
                        WHERE c.contype = 'f'
                          AND ns.nspname = 'public'
                          AND cls.relkind = 'r'
                    LOOP
                        SELECT EXISTS (
                            SELECT 1
                            FROM pg_index i
                            WHERE i.indrelid = fk.conrelid
                              AND i.indisvalid
                              AND i.indpred IS NULL
                              AND (i.indkey::int2[])[1:array_length(fk.conkey, 1)] = fk.conkey
                        ) INTO has_idx;

                        IF NOT has_idx THEN
                            SELECT
                                string_agg(a.attname, '_' ORDER BY k.ord),
                                string_agg(quote_ident(a.attname), ', ' ORDER BY k.ord)
                            INTO col_names, col_sql
                            FROM unnest(fk.conkey) WITH ORDINALITY AS k(attnum, ord)
                            JOIN pg_attribute a ON a.attrelid = fk.conrelid AND a.attnum = k.attnum;

                            IF col_sql IS NOT NULL THEN
                                idx_name := 'ix_fk_' || left(fk.table_name || '_' || col_names, 48) || '_' || left(md5(fk.table_name || ':' || col_names), 8);
                                EXECUTE format(
                                    'CREATE INDEX IF NOT EXISTS %I ON public.%I (%s)',
                                    idx_name, fk.table_name, col_sql
                                );
                            END IF;
                        END IF;
                    END LOOP;
                END $$;
            """)
        )


def downgrade() -> None:
    raise RuntimeError(
        "Baseline schema holds operational data and tenant security policies. "
        "Export and back up all data before designing a destructive rollback."
    )
