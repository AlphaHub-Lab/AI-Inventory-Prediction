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

base_url = (_require_db_url("admin_db"))
conn = psycopg2.connect(base_url)
cur = conn.cursor()

cur.execute("""
    SELECT table_name 
    FROM information_schema.tables 
    WHERE table_schema = 'public'
    ORDER BY table_name;
""")
tables = [t[0] for t in cur.fetchall()]
print(f"Total tables in admin_db: {len(tables)}")
print(tables)

for t in ['businesses', 'users', 'database_registry', 'roles', 'user_permissions', 'auth_sessions', 'audit_logs']:
    if t in tables:
        cur.execute(f"SELECT column_name, data_type, is_nullable FROM information_schema.columns WHERE table_schema = 'public' AND table_name = '{t}' ORDER BY ordinal_position;")
        cols = cur.fetchall()
        print(f"\n--- {t} ---")
        for c in cols:
            print(f"  {c[0]} ({c[1]}, nullable={c[2]})")

conn.close()
