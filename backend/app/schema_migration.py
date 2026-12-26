"""
SQLite-only schema compatibility helper for local tests and desktop development.

PostgreSQL schema management (tables, constraints, indexes, RLS, role grants)
is owned exclusively by the frozen Alembic baseline in backend/migrations/.
ensure_schema_compatibility() is an immediate no-op on PostgreSQL.
"""

import logging
import os
import uuid

from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from .db import Base
from . import models  # noqa: F401 - register model metadata
from .security import hash_password

logger = logging.getLogger("schema_migration")

_REGISTRY_SEEDS = (
    ("admin_db", "admin", None),
    ("master_medical", "master", "medical"),
    ("master_grocery", "master", "grocery"),
    ("master_restaurant", "master", "restaurant"),
    ("master_stationery", "master", "stationery"),
    ("master_dairy", "master", "dairy"),
)

_SQLITE_COMPAT_COLUMNS: dict[str, list[tuple[str, str]]] = {
    "businesses": [
        ("owner_phone", "VARCHAR(40)"),
        ("owner_personal_email", "VARCHAR(255)"),
        ("phone", "VARCHAR(40)"),
        ("address", "TEXT"),
        ("business_type", "VARCHAR(30) DEFAULT 'grocery'"),
        ("master_database_name", "VARCHAR(63) DEFAULT 'master_grocery'"),
        ("local_database_name", "VARCHAR(63)"),
        ("is_active", "BOOLEAN DEFAULT 1"),
    ],
    "users": [
        ("business_id", "VARCHAR(64)"),
    ],
    "checkout_transactions": [
        ("customer_prescribed_by", "VARCHAR(180)"),
        ("customer_address", "TEXT"),
        ("business_id", "VARCHAR(64)"),
    ],
    "checkout_items": [
        ("product_sku", "VARCHAR(50) DEFAULT ''"),
        ("business_id", "VARCHAR(64)"),
        ("selected_weight_g", "INTEGER"),
        ("weight_unit", "VARCHAR(2)"),
    ],
}

_schema_ensured: set[str] = set()


def _run_sqlite_stmt(engine: Engine, stmt: str, desc: str) -> None:
    try:
        with engine.begin() as conn:
            conn.execute(text(stmt))
    except Exception as exc:
        logger.warning("SQLite schema compatibility notice [%s]: %s", desc, exc)


def ensure_schema_compatibility(engine: Engine, is_local_db: bool = False) -> None:
    """Ensure SQLite schema tables, compatibility columns, and core seeds exist.

    Immediately returns as a no-op on PostgreSQL (and any non-SQLite dialect);
    all PostgreSQL DDL and security policies must be applied via Alembic.
    """
    del is_local_db  # Retained for signature compatibility with older callers.
    dialect_name = engine.dialect.name.lower()
    if dialect_name != "sqlite":
        logger.info(
            "Skipping runtime schema compatibility DDL for %s; apply Alembic migrations explicitly.",
            dialect_name,
        )
        return

    # Skip caching in-memory SQLite URLs so distinct test engines are always initialized.
    db_path = (engine.url.database or "").strip()
    is_in_memory = not db_path or db_path == ":memory:"
    url_key = str(engine.url)
    if not is_in_memory and url_key in _schema_ensured:
        return

    try:
        Base.metadata.create_all(bind=engine)
    except Exception as exc:
        logger.warning("SQLite metadata create_all non-fatal warning: %s", exc)

    inspector = inspect(engine)
    existing_tables = set(inspector.get_table_names())

    for tbl, cols in _SQLITE_COMPAT_COLUMNS.items():
        if tbl in existing_tables:
            existing_cols = {c["name"] for c in inspector.get_columns(tbl)}
            for col_name, col_type in cols:
                if col_name not in existing_cols:
                    _run_sqlite_stmt(
                        engine,
                        f"ALTER TABLE {tbl} ADD COLUMN {col_name} {col_type}",
                        f"sqlite_col_{tbl}_{col_name}",
                    )

    if "database_registry" in existing_tables:
        for dbname, dbtype, btype in _REGISTRY_SEEDS:
            try:
                with engine.begin() as conn:
                    conn.execute(
                        text(
                            "INSERT OR IGNORE INTO database_registry "
                            "(database_name, database_type, business_type, status, created_at) "
                            "VALUES (:dbname, :dbtype, :btype, 'active', CURRENT_TIMESTAMP)"
                        ),
                        {"dbname": dbname, "dbtype": dbtype, "btype": btype},
                    )
            except Exception as exc:
                logger.warning("SQLite database_registry seed notice for %s: %s", dbname, exc)

    for role_name in ("admin", "business_owner", "associate"):
        try:
            with engine.begin() as conn:
                if not conn.execute(
                    text("SELECT 1 FROM roles WHERE name = :name"),
                    {"name": role_name},
                ).fetchone():
                    conn.execute(
                        text("INSERT INTO roles (id, name, description) VALUES (:id, :name, :desc)"),
                        {
                            "id": str(uuid.uuid4()),
                            "name": role_name,
                            "desc": f"{role_name.replace('_', ' ').title()} role",
                        },
                    )
        except Exception as exc:
            logger.warning("SQLite roles seeding warning: %s", exc)

    # Optionally bootstrap a Super Administrator from explicit environment variables.
    try:
        admin_email = os.getenv("BOOTSTRAP_ADMIN_EMAIL", "").strip().lower()
        admin_password = os.getenv("BOOTSTRAP_ADMIN_PASSWORD", "")
        admin_name = (
            os.getenv("BOOTSTRAP_ADMIN_FULL_NAME", "System Administrator").strip()
            or "System Administrator"
        )
        if admin_email and admin_password:
            with engine.begin() as conn:
                admin_exists = conn.execute(
                    text("SELECT 1 FROM users WHERE role = 'admin' LIMIT 1")
                ).fetchone()
                email_exists = conn.execute(
                    text("SELECT 1 FROM users WHERE lower(email) = :email LIMIT 1"),
                    {"email": admin_email},
                ).fetchone()
                if not admin_exists and not email_exists:
                    conn.execute(
                        text(
                            "INSERT OR IGNORE INTO users "
                            "(id, email, full_name, password_hash, role, is_active, created_at, updated_at) "
                            "VALUES (:id, :email, :name, :pw, 'admin', 1, CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)"
                        ),
                        {
                            "id": str(uuid.uuid4()),
                            "email": admin_email,
                            "name": admin_name,
                            "pw": hash_password(admin_password),
                        },
                    )
    except Exception as exc:
        logger.warning("SQLite admin user seed warning: %s", exc)

    if not is_in_memory:
        _schema_ensured.add(url_key)
    logger.info("SQLite schema compatibility check completed successfully.")
