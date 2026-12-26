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

base_url = (_require_base_db_url())
db_names = ['admin_db', 'master_medical', 'master_grocery', 'master_restaurant', 'master_stationery', 'master_dairy']

for dbname in db_names:
    try:
        conn = psycopg2.connect(base_url + dbname)
        cur = conn.cursor()
        cur.execute("""
            SELECT table_schema, table_name 
            FROM information_schema.tables 
            WHERE table_schema NOT IN ('information_schema', 'pg_catalog')
            ORDER BY table_schema, table_name;
        """)
        tables = cur.fetchall()
        print(f"=== {dbname} ({len(tables)} tables) ===")
        for s, t in tables[:25]:
            print(f"  {s}.{t}")
        if len(tables) > 25:
            print(f"  ... and {len(tables)-25} more")
        conn.close()
    except Exception as e:
        print(f"Error connecting to {dbname}: {e}")
