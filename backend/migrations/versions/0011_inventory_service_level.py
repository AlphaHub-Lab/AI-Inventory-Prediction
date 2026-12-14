"""add configurable inventory service level for dynamic safety stock

Revision ID: 0011_inventory_service_level
Revises: 0010_data_foundation
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect


revision = "0011_inventory_service_level"
down_revision = "0010_data_foundation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("products")}
    if "target_service_level" not in columns:
        op.add_column(
            "products",
            sa.Column("target_service_level", sa.Float(), nullable=False, server_default="0.95"),
        )
    checks = {constraint.get("name") for constraint in inspect(bind).get_check_constraints("products")}
    if "ck_products_target_service_level" not in checks:
        op.create_check_constraint(
            "ck_products_target_service_level",
            "products",
            "target_service_level >= 0.5 AND target_service_level <= 0.999",
        )


def downgrade() -> None:
    op.drop_constraint("ck_products_target_service_level", "products", type_="check")
    op.drop_column("products", "target_service_level")
