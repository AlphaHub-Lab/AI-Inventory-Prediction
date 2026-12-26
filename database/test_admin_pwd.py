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
import bcrypt
import psycopg as psycopg2

def _verify_password(plain: str, hashed: str) -> bool:
    if not plain or not hashed:
        return False
    encoded = plain.encode("utf-8")
    if len(encoded) > 72:
        return False
    try:
        return bcrypt.checkpw(encoded, hashed.encode("utf-8"))
    except (ValueError, TypeError):
        return False

conn = psycopg2.connect((_require_db_url("admin_db")))
cur = conn.cursor()
cur.execute("SELECT id, email, password_hash, role, is_active FROM users WHERE email = 'admin@inventory.example.com';")
row = cur.fetchone()
print("Admin user:", row[:2], row[3:])
if row:
    matches = _verify_password(_os.environ["DEMO_ADMIN_PASSWORD"], row[2])
    print("DEMO_ADMIN_PASSWORD matches:", matches)
conn.close()
