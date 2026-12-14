"""add tenant-scoped receipt staging and completed purchase records

Revision ID: 0013_shared_receipts_purchases
Revises: 0012_purchase_order_receiving
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy import inspect

revision = "0013_shared_receipts_purchases"
down_revision = "0012_purchase_order_receiving"
branch_labels = None
depends_on = None


def _add_columns(table: str, columns: list[sa.Column]) -> None:
    existing = {column["name"] for column in inspect(op.get_bind()).get_columns(table)}
    for column in columns:
        if column.name not in existing:
            op.add_column(table, column)


def _create_table_if_missing(table: str, *columns_and_constraints) -> None:
    if table not in inspect(op.get_bind()).get_table_names():
        op.create_table(table, *columns_and_constraints)


def _create_index_if_missing(name: str, table: str, columns: list[str]) -> None:
    indexes = {index["name"] for index in inspect(op.get_bind()).get_indexes(table)}
    if name not in indexes:
        op.create_index(name, table, columns)


def upgrade() -> None:
    _add_columns("suppliers", [sa.Column("gstin", sa.String(20), nullable=True)])
    _add_columns("products", [
        sa.Column("brand", sa.String(120), nullable=True),
        sa.Column("subcategory", sa.String(120), nullable=True),
        sa.Column("description", sa.Text(), nullable=True),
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
    ])
    _create_index_if_missing("ix_products_barcode", "products", ["barcode"])

    _create_table_if_missing(
        "supplier_purchases",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Uuid(as_uuid=False), sa.ForeignKey("businesses.id"), nullable=True, index=True),
        sa.Column("supplier_id", sa.Uuid(as_uuid=False), sa.ForeignKey("suppliers.id"), nullable=False),
        sa.Column("invoice_number", sa.String(100), nullable=False),
        sa.Column("purchase_date", sa.Date(), nullable=False),
        sa.Column("subtotal", sa.Numeric(14, 2), nullable=False),
        sa.Column("gst_amount", sa.Numeric(14, 2), nullable=False, server_default="0"),
        sa.Column("total_amount", sa.Numeric(14, 2), nullable=False),
        sa.Column("payment_status", sa.String(30), nullable=False, server_default="PAID"),
        sa.Column("source", sa.String(30), nullable=False, server_default="receipt_ai"),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.UniqueConstraint("business_id", "supplier_id", "invoice_number", name="uq_supplier_purchase_business_invoice"),
    )
    _create_table_if_missing(
        "supplier_purchase_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Uuid(as_uuid=False), sa.ForeignKey("businesses.id"), nullable=True, index=True),
        sa.Column("purchase_id", sa.Integer(), sa.ForeignKey("supplier_purchases.id", ondelete="CASCADE"), nullable=False),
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
    _create_table_if_missing(
        "tenant_receipt_imports",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Uuid(as_uuid=False), sa.ForeignKey("businesses.id"), nullable=True, index=True),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("file_hash", sa.String(64), nullable=True),
        sa.Column("duplicate_warning", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("uploaded_by", sa.String(255), nullable=False),
        sa.Column("supplier_id", sa.Uuid(as_uuid=False), sa.ForeignKey("suppliers.id"), nullable=True),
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
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.Column("updated_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
    )
    _create_index_if_missing("ix_tenant_receipt_imports_file_hash", "tenant_receipt_imports", ["file_hash"])
    _create_table_if_missing(
        "tenant_receipt_import_items",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_id", sa.Uuid(as_uuid=False), sa.ForeignKey("businesses.id"), nullable=True, index=True),
        sa.Column("receipt_import_id", sa.Integer(), sa.ForeignKey("tenant_receipt_imports.id", ondelete="CASCADE"), nullable=False),
        sa.Column("raw_product_name", sa.String(255), nullable=False),
        sa.Column("matched_product_id", sa.Integer(), sa.ForeignKey("products.id"), nullable=True),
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
    _create_index_if_missing("ix_tenant_receipt_import_items_receipt_import_id", "tenant_receipt_import_items", ["receipt_import_id"])
    for table in ("supplier_purchases", "supplier_purchase_items", "tenant_receipt_imports", "tenant_receipt_import_items"):
        index_name = f"ix_{table}_business_id"
        _create_index_if_missing(index_name, table, ["business_id"])

    # Tables added after migration 0009 need their own explicit PostgreSQL RLS policies.
    if op.get_bind().dialect.name == "postgresql":
        for table in ("supplier_purchases", "supplier_purchase_items", "tenant_receipt_imports", "tenant_receipt_import_items"):
            op.execute(sa.text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            op.execute(sa.text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
            op.execute(sa.text(f"DROP POLICY IF EXISTS tenant_isolation ON {table}"))
            op.execute(sa.text(f"""
                CREATE POLICY tenant_isolation ON {table}
                USING (
                    business_id::text = NULLIF(current_setting('app.business_id', true), '')
                    OR current_setting('app.super_admin', true) = 'true'
                )
                WITH CHECK (
                    business_id::text = NULLIF(current_setting('app.business_id', true), '')
                    OR current_setting('app.super_admin', true) = 'true'
                )
            """))


def downgrade() -> None:
    raise RuntimeError(
        "Migration 0013 stores receipt and purchase history. Back up and export that history "
        "before designing a downgrade; this migration intentionally has no destructive rollback."
    )
