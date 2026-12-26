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
master_dbs = ['master_medical', 'master_grocery', 'master_restaurant', 'master_stationery', 'master_dairy']

for mdb in master_dbs:
    conn = psycopg2.connect(base_url + mdb)
    cur = conn.cursor()
    print(f"\n=================== {mdb} ===================")
    cur.execute("""
        SELECT table_name FROM information_schema.tables 
        WHERE table_schema = 'catalog'
    """)
    tables = [t[0] for t in cur.fetchall()]
    print("Tables in catalog schema:", tables)
    for t in tables:
        cur.execute(f"SELECT COUNT(*) FROM catalog.{t};")
        cnt = cur.fetchone()[0]
        cur.execute(f"SELECT column_name, data_type FROM information_schema.columns WHERE table_schema = 'catalog' AND table_name = '{t}' LIMIT 8;")
        cols = [c[0] for c in cur.fetchall()]
        print(f"  catalog.{t}: {cnt} rows, cols: {cols}")
    conn.close()
