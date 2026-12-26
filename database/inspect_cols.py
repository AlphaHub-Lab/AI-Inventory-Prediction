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

def show_cols(table):
    cur.execute(f"SELECT column_name, data_type FROM information_schema.columns WHERE table_name = '{table}';")
    cols = cur.fetchall()
    print(f"Columns in {table}:", cols)

show_cols('businesses')
show_cols('users')
show_cols('database_registry')
show_cols('auth_sessions')

cur.execute("SELECT * FROM businesses;")
print("Businesses rows:", cur.fetchall())

cur.execute("SELECT * FROM database_registry;")
print("Database registry rows:", cur.fetchall())

conn.close()
