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
conn = psycopg2.connect(base_url + 'admin_db')
cur = conn.cursor()

print("--- USERS in admin_db ---")
cur.execute("SELECT id, email, role, is_active FROM users;")
for r in cur.fetchall():
    print(r)

print("\n--- BUSINESSES in admin_db ---")
cur.execute("SELECT id, name, business_type, master_database_name, local_database_name, status FROM businesses;")
for r in cur.fetchall():
    print(r)

print("\n--- DATABASE REGISTRY in admin_db ---")
cur.execute("SELECT id, database_name, database_type, business_type, business_id, status FROM database_registry;")
for r in cur.fetchall():
    print(r)

conn.close()
