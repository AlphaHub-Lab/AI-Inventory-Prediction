import os as _os
from urllib.parse import urlparse as _urlparse, urlunparse as _urlunparse
def _require_db_url(_dbname=None):
    _raw = _os.environ.get("MIGRATION_DATABASE_URL") or _os.environ.get("DATABASE_URL") or ""
    if not _raw:
        raise RuntimeError("Set MIGRATION_DATABASE_URL or DATABASE_URL in your environment before running this script.")
    _raw = _raw.replace("postgresql+psycopg://", "postgresql://").replace("postgresql+psycopg2://", "postgresql://").replace("postgres://", "postgresql://")
    if _dbname is None:
        return _raw
    _p = _urlparse(_raw)
    return _urlunparse(_p._replace(path="/" + _dbname))
def _require_base_db_url():
    _u = _require_db_url("")
    return _u if _u.endswith("/") else _u + "/"
import psycopg as psycopg2

CONNECTION_STRING = (_require_db_url("postgres"))

def main():
    conn = psycopg2.connect(CONNECTION_STRING)
    cur = conn.cursor()
    
    print("Checking current columns...")
    for tbl in ['purchase_orders', 'purchase_order_items']:
        cur.execute("SELECT column_name, data_type FROM information_schema.columns WHERE table_name = %s AND table_schema = 'public'", (tbl,))
        cols = cur.fetchall()
        print(f"\n{tbl} columns:")
        for c in cols:
            print(f"  {c[0]} ({c[1]})")

    print("\nAdding missing compatibility columns to purchase_orders and purchase_order_items...")
    cur.execute("""
    -- purchase_orders
    ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS po_number VARCHAR(100);
    ALTER TABLE purchase_orders ADD COLUMN IF NOT EXISTS total_amount NUMERIC(14,2) DEFAULT 0;
    
    -- In case po_number is null for existing rows, backfill with default PO-xxxx
    UPDATE purchase_orders SET po_number = 'PO-' || id WHERE po_number IS NULL;
    
    -- purchase_order_items
    ALTER TABLE purchase_order_items ADD COLUMN IF NOT EXISTS total_price NUMERIC(14,2) DEFAULT 0;
    """)
    conn.commit()
    print("Compatibility columns added successfully!")
    
    cur.close()
    conn.close()

if __name__ == '__main__':
    main()
