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

def _hash_password(password: str) -> str:
    encoded = password.encode("utf-8")
    if len(encoded) > 72:
        raise ValueError("Password must not exceed 72 UTF-8 bytes")
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("utf-8")

admin_hash = _hash_password(_os.environ["DEMO_ADMIN_PASSWORD"])
owner_hash = _hash_password(_os.environ["DEMO_OWNER_PASSWORD"])
staff_hash = _hash_password(_os.environ["DEMO_STAFF_PASSWORD"])

conn = psycopg2.connect((_require_db_url("admin_db")))
cur = conn.cursor()

# 1. Update admin password
cur.execute("UPDATE users SET password_hash = %s WHERE email = 'admin@inventory.example.com';", (admin_hash,))
print("Updated admin@inventory.example.com password from DEMO_ADMIN_PASSWORD")

# 2. Update owner password
cur.execute("UPDATE users SET password_hash = %s WHERE email = 'Amogh@gmail.com';", (owner_hash,))
print("Updated Amogh@gmail.com password from DEMO_OWNER_PASSWORD")

# 3. Add associate if not exists
cur.execute("SELECT id FROM users WHERE email = 'staff@medical.local';")
staff = cur.fetchone()
if not staff:
    cur.execute("""
        INSERT INTO users (email, full_name, password_hash, role, is_active, business_id, created_at, updated_at)
        VALUES ('staff@medical.local', 'Sarah Staff', %s, 'associate', TRUE, 1, NOW(), NOW())
        RETURNING id;
    """, (staff_hash,))
    staff_id = cur.fetchone()[0]
    print(f"Created associate staff@medical.local (id={staff_id}) with password from DEMO_STAFF_PASSWORD")
    # Grant initial operational permissions to staff (including receipt permissions!)
    permissions = [
        "inventory.view", "inventory.create", "inventory.update",
        "sales.view", "sales.create",
        "orders.view", "orders.create",
        "reorder.view", "reorder.create",
        "receipt.scan", "receipt.extract", "receipt.review", "receipt.import"
    ]
    for p in permissions:
        cur.execute("""
            INSERT INTO user_permissions (user_id, permission, granted_by, created_at)
            VALUES (%s, %s, 2, NOW())
            ON CONFLICT DO NOTHING;
        """, (staff_id, p))
    print(f"Granted {len(permissions)} permissions to associate {staff_id}")
else:
    cur.execute("UPDATE users SET password_hash = %s WHERE email = 'staff@medical.local';", (staff_hash,))
    print("Updated staff@medical.local password from DEMO_STAFF_PASSWORD")

# 4. Register local_business_1 in database_registry
cur.execute("SELECT id FROM database_registry WHERE database_name = 'local_business_1';")
if not cur.fetchone():
    cur.execute("""
        INSERT INTO database_registry (database_name, database_type, business_type, business_id, status, created_at)
        VALUES ('local_business_1', 'local', 'medical', 1, 'active', NOW());
    """)
    print("Registered local_business_1 in database_registry")

conn.commit()
cur.close()
conn.close()
