"""Add indexes for common inventory and reporting reads.

PostgreSQL builds these concurrently to reduce write blocking. This revision
does not remove existing indexes or change application data.
"""
from alembic import op

revision = "0003_reporting_indexes"
down_revision = "0002_align_live_parity"
branch_labels = None
depends_on = None

INDEXES = (
    ("ix_stockwise_products_business_name", "products", "business_id, name"),
    ("ix_stockwise_sales_business_date", "sales", "business_id, date"),
    ("ix_stockwise_forecasts_business_date", "forecasts", "business_id, forecast_date"),
    ("ix_stockwise_batches_business_expiry", "inventory_batches", "business_id, expiry_date"),
    ("ix_stockwise_receipts_business_created", "tenant_receipt_imports", "business_id, created_at"),
    ("ix_stockwise_orders_business_status_created", "purchase_orders", "business_id, status, created_at"),
)


def upgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    with op.get_context().autocommit_block():
        for name, table, columns in INDEXES:
            op.execute(f"CREATE INDEX CONCURRENTLY IF NOT EXISTS {name} ON {table} ({columns})")


def downgrade() -> None:
    if op.get_bind().dialect.name != "postgresql":
        return
    with op.get_context().autocommit_block():
        for name, _, _ in reversed(INDEXES):
            op.execute(f"DROP INDEX CONCURRENTLY IF EXISTS {name}")
