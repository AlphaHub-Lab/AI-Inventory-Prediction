"""add stock movement snapshots and sales aggregation indexes

Revision ID: 0010_data_foundation
Revises: 0009_tenant_row_level_security
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0010_data_foundation"
down_revision = "0009_tenant_row_level_security"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    inspector = inspect(bind)
    columns = {column["name"] for column in inspector.get_columns("inventory_transactions")}
    additions = [
        sa.Column("stock_before", sa.Integer(), nullable=True),
        sa.Column("stock_after", sa.Integer(), nullable=True),
        sa.Column("weight_before_g", sa.Integer(), nullable=True),
        sa.Column("weight_after_g", sa.Integer(), nullable=True),
        sa.Column("source", sa.String(30), nullable=False, server_default="legacy"),
        sa.Column("reference_id", sa.String(100), nullable=True),
    ]
    for column in additions:
        if column.name not in columns:
            op.add_column("inventory_transactions", column)

    sale_columns = {column["name"] for column in inspect(bind).get_columns("sales")}
    if "data_source" not in sale_columns:
        op.add_column("sales", sa.Column("data_source", sa.String(30), nullable=False, server_default="legacy"))

    check_names = {constraint.get("name") for constraint in inspect(bind).get_check_constraints("inventory_transactions")}
    if "ck_inventory_stock_snapshot_consistent" not in check_names:
        op.create_check_constraint(
            "ck_inventory_stock_snapshot_consistent",
            "inventory_transactions",
            "(stock_before IS NULL AND stock_after IS NULL) OR "
            "(stock_before IS NOT NULL AND stock_after IS NOT NULL AND stock_before >= 0 AND "
            "stock_after >= 0 AND stock_after - stock_before = quantity_delta)",
        )
    if "ck_inventory_weight_snapshot_consistent" not in check_names:
        op.create_check_constraint(
            "ck_inventory_weight_snapshot_consistent",
            "inventory_transactions",
            "(weight_before_g IS NULL AND weight_after_g IS NULL) OR "
            "(weight_before_g IS NOT NULL AND weight_after_g IS NOT NULL AND weight_before_g >= 0 AND "
            "weight_after_g >= 0 AND "
            "weight_delta_g IS NOT NULL AND weight_after_g - weight_before_g = weight_delta_g)",
        )

    indexes = {index["name"] for index in inspect(bind).get_indexes("inventory_transactions")}
    if "ix_inventory_movements_business_product_time" not in indexes:
        op.create_index(
            "ix_inventory_movements_business_product_time",
            "inventory_transactions",
            ["business_id", "product_id", "created_at"],
        )
    sale_indexes = {index["name"] for index in inspect(bind).get_indexes("sales")}
    if "ix_sales_business_product_day" not in sale_indexes:
        op.create_index("ix_sales_business_product_day", "sales", ["business_id", "product_id", "date"])


def downgrade() -> None:
    op.drop_index("ix_sales_business_product_day", table_name="sales")
    op.drop_index("ix_inventory_movements_business_product_time", table_name="inventory_transactions")
    op.drop_constraint("ck_inventory_weight_snapshot_consistent", "inventory_transactions", type_="check")
    op.drop_constraint("ck_inventory_stock_snapshot_consistent", "inventory_transactions", type_="check")
    op.drop_column("inventory_transactions", "reference_id")
    op.drop_column("sales", "data_source")
    op.drop_column("inventory_transactions", "source")
    op.drop_column("inventory_transactions", "weight_after_g")
    op.drop_column("inventory_transactions", "weight_before_g")
    op.drop_column("inventory_transactions", "stock_after")
    op.drop_column("inventory_transactions", "stock_before")
