"""track quantities received on each purchase order line

Revision ID: 0012_purchase_order_receiving
Revises: 0011_inventory_service_level
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0012_purchase_order_receiving"
down_revision = "0011_inventory_service_level"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("purchase_order_items")}
    if "received_quantity" not in columns:
        op.add_column("purchase_order_items", sa.Column("received_quantity", sa.Integer(), nullable=False, server_default="0"))


def downgrade() -> None:
    columns = {column["name"] for column in inspect(op.get_bind()).get_columns("purchase_order_items")}
    if "received_quantity" in columns:
        op.drop_column("purchase_order_items", "received_quantity")
