"""add tenant-scoped reorder basket storage for shared deployments

Revision ID: 0014_shared_reorder_basket
Revises: 0013_shared_receipts_purchases
"""
import os

from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0014_shared_reorder_basket"
down_revision = "0013_shared_receipts_purchases"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if "reorder_basket_items" not in inspect(op.get_bind()).get_table_names():
        op.create_table(
            "reorder_basket_items",
            sa.Column("id", sa.Integer(), primary_key=True),
            sa.Column("business_id", sa.Uuid(as_uuid=False), sa.ForeignKey("businesses.id"), nullable=True),
            sa.Column("product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=True),
            sa.Column("supplier_id", sa.Uuid(as_uuid=False), sa.ForeignKey("suppliers.id"), nullable=True),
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
            sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
            sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        )
    inspector = inspect(op.get_bind())
    indexes = {item["name"] for item in inspector.get_indexes("reorder_basket_items")}
    for name, columns in (
        ("ix_reorder_basket_business_status", ["business_id", "status"]),
        ("ix_reorder_basket_product", ["business_id", "product_id"]),
    ):
        if name not in indexes:
            op.create_index(name, "reorder_basket_items", columns)

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE reorder_basket_items ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE reorder_basket_items FORCE ROW LEVEL SECURITY")
        op.execute("DROP POLICY IF EXISTS tenant_isolation ON reorder_basket_items")
        op.execute(sa.text("""
            CREATE POLICY tenant_isolation ON reorder_basket_items
            USING (
                business_id::text = NULLIF(current_setting('app.business_id', true), '')
                OR current_setting('app.super_admin', true) = 'true'
            )
            WITH CHECK (
                business_id::text = NULLIF(current_setting('app.business_id', true), '')
                OR current_setting('app.super_admin', true) = 'true'
            )
        """))
        role = os.getenv("RUNTIME_DB_ROLE", "stockwise_app")
        if role and role.replace("_", "").isalnum():
            exists = op.get_bind().execute(sa.text("SELECT 1 FROM pg_roles WHERE rolname = :role"), {"role": role}).scalar()
            if exists:
                quoted_role = op.get_bind().dialect.identifier_preparer.quote(role)
                op.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON TABLE reorder_basket_items TO {quoted_role}")
                sequence = op.get_bind().execute(sa.text("SELECT pg_get_serial_sequence('reorder_basket_items', 'id')")).scalar()
                if sequence:
                    quoted_sequence = op.get_bind().dialect.identifier_preparer.quote(sequence.split(".")[-1])
                    op.execute(f"GRANT USAGE, SELECT ON SEQUENCE {quoted_sequence} TO {quoted_role}")


def downgrade() -> None:
    raise RuntimeError("Reorder history is operational data; export it before any destructive downgrade.")
