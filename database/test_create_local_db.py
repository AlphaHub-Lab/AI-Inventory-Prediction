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

def ensure_database(dbname):
    conn = psycopg2.connect(base_url + 'postgres')
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s;", (dbname,))
    exists = cur.fetchone()
    if not exists:
        print(f"Creating database {dbname}...")
        cur.execute(f'CREATE DATABASE "{dbname}";')
        print(f"Database {dbname} created successfully.")
    else:
        print(f"Database {dbname} already exists.")
    cur.close()
    conn.close()

ensure_database("local_business_1")

# Now connect to local_business_1 to verify
conn = psycopg2.connect(base_url + "local_business_1")
cur = conn.cursor()
cur.execute("SELECT current_database();")
print("Connected to:", cur.fetchone()[0])
cur.close()
conn.close()
