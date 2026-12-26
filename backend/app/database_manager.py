"""
Multi-Tenant PostgreSQL Database Router & Connection Pool Manager.

Canonical deployment uses shared-database mode in `postgres` with tenant-keyed
tables (`business_id` + forced PostgreSQL RLS) and five immutable shared
`master_<business_type>` catalog databases.

When `DATABASE_TOPOLOGY=dedicated` is explicitly configured on a PostgreSQL
cluster that permits `CREATE DATABASE`, `provision_new_business_database()`
creates an isolated `local_business_<id>` database and runs the frozen
Alembic baseline (`upgrade head`) programmatically.
"""

import logging
import os
from pathlib import Path
import re
import threading
import time
from typing import Dict
from urllib.parse import urlparse, urlunparse

from sqlalchemy import create_engine, pool
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from .config import get_settings, normalize_database_url
from .db import (
    SessionLocal as PrimarySessionLocal,
    TenantAwareSession,
    _bool_env,
    _int_env,
    attach_query_stats_listeners,
    build_postgres_connect_args,
    engine as primary_engine,
)

logger = logging.getLogger("database_manager")
# Retained as singleton alias because unit tests monkeypatch database_manager.settings.database_topology.
# Internal functions call get_settings() so cache clears or runtime updates are respected.
settings = get_settings()

_BACKEND_DIR = Path(__file__).resolve().parents[1]
_ENGINE_LOCK = threading.Lock()
_ENGINES: Dict[str, Engine] = {}
_SESSION_MAKERS: Dict[str, sessionmaker] = {}

_MASTER_DB_UNAVAILABLE_TTL_SECONDS = 120.0
_MASTER_CB_LOCK = threading.Lock()
_MASTER_DB_FAILURES: Dict[str, float] = {}


def _primary_database_name() -> str:
    raw_url = get_settings().database_url
    if raw_url.startswith("sqlite"):
        return "postgres"
    return urlparse(raw_url).path.lstrip("/") or "postgres"


def get_base_postgres_url() -> str:
    """Extract base connection URL without database name."""
    raw_url = normalize_database_url(get_settings().database_url)
    if raw_url.startswith("sqlite"):
        return raw_url

    parsed = urlparse(raw_url)
    # Keep query parameters (such as sslmode=require) after removing the DB path.
    return urlunparse(parsed._replace(path=""))


def database_url_for(dbname: str, *, sqlalchemy_driver: bool = True) -> str:
    """Build a database-specific URL while preserving URL query options."""
    current_db_url = get_settings().database_url
    if current_db_url.startswith("sqlite"):
        return current_db_url
    base = get_base_postgres_url()
    scheme = "postgresql+psycopg" if sqlalchemy_driver else "postgresql"
    return urlunparse(urlparse(base)._replace(scheme=scheme, path=f"/{dbname}"))


def _migration_url_for(dbname: str, *, sqlalchemy_driver: bool = True) -> str:
    """Prefer MIGRATION_DATABASE_URL for admin/DDL tasks, falling back to DATABASE_URL."""
    current_settings = get_settings()
    if current_settings.migration_database_url:
        raw_mig = normalize_database_url(current_settings.migration_database_url.get_secret_value())
        if not raw_mig.startswith("sqlite"):
            scheme = "postgresql+psycopg" if sqlalchemy_driver else "postgresql"
            return urlunparse(urlparse(raw_mig)._replace(scheme=scheme, path=f"/{dbname}"))
    return database_url_for(dbname, sqlalchemy_driver=sqlalchemy_driver)


def get_engine_for_db(dbname: str, *, ensure_schema: bool = True) -> Engine:
    """Get or create a pooled SQLAlchemy engine for a specific database."""
    safe_dbname = re.sub(r"[^a-zA-Z0-9_-]", "", dbname) or _primary_database_name()
    shared_mode = is_single_database_mode()
    primary_dbname = _primary_database_name()

    with _ENGINE_LOCK:
        if shared_mode and safe_dbname == primary_dbname:
            _ENGINES[safe_dbname] = primary_engine
            _SESSION_MAKERS[safe_dbname] = PrimarySessionLocal
            return primary_engine

        if safe_dbname not in _ENGINES:
            db_url = database_url_for(safe_dbname)
            is_master_db = safe_dbname.startswith("master_")
            default_pre_ping = False if "pooler.supabase.com" in db_url else True
            engine_kwargs: dict = {
                "pool_pre_ping": _bool_env("DB_POOL_PRE_PING", default_pre_ping),
            }
            if not db_url.startswith("sqlite"):
                if is_master_db and shared_mode:
                    pool_size = 1
                    max_overflow = 0
                    connect_timeout = 5
                else:
                    pool_size = _int_env("DB_POOL_SIZE", 2 if shared_mode else 5)
                    max_overflow = _int_env("DB_MAX_OVERFLOW", 3 if shared_mode else 5)
                    connect_timeout = 10 if shared_mode else 30
                engine_kwargs.update({
                    "pool_size": pool_size,
                    "max_overflow": max_overflow,
                    "pool_timeout": _int_env("DB_POOL_TIMEOUT", 10),
                    "pool_recycle": _int_env("DB_POOL_RECYCLE", 900),
                    "connect_args": build_postgres_connect_args(db_url, connect_timeout=connect_timeout),
                })
            else:
                engine_kwargs["connect_args"] = {"check_same_thread": False}
            new_engine = create_engine(db_url, **engine_kwargs)
            attach_query_stats_listeners(new_engine)
            _ENGINES[safe_dbname] = new_engine
            _SESSION_MAKERS[safe_dbname] = sessionmaker(
                autocommit=False,
                autoflush=False,
                bind=new_engine,
                class_=TenantAwareSession,
            )
        target_engine = _ENGINES[safe_dbname]

    if ensure_schema and target_engine.dialect.name.lower() == "sqlite":
        try:
            from .schema_migration import ensure_schema_compatibility
            ensure_schema_compatibility(target_engine)
        except Exception as exc:
            logger.warning("Notice ensuring SQLite schema for %s: %s", safe_dbname, exc)
    return target_engine


def is_single_database_mode() -> bool:
    """True if using single-database mode (Vercel, Supabase, Neon, or unified database)."""
    current_settings = get_settings()
    topology = current_settings.database_topology
    if topology == "dedicated":
        return False
    if topology == "shared":
        return True
    if os.getenv("SINGLE_DATABASE_MODE", "").lower() in ("1", "true", "yes"):
        return True
    if bool(os.getenv("VERCEL") or os.getenv("VERCEL_ENV") or os.getenv("AWS_LAMBDA_FUNCTION_NAME")):
        return True
    raw_url = current_settings.database_url.lower()
    if "pooler.supabase.com" in raw_url or "supabase.co" in raw_url or "neon.tech" in raw_url:
        return True
    parsed = urlparse(current_settings.database_url)
    target = parsed.path.lstrip("/")
    if target in ("inventory_system", "postgres", "admin_db", "neondb", "defaultdb"):
        return True
    return False


def get_session_for_db(dbname: str, *, ensure_schema: bool = True) -> Session:
    """Create a new SQLAlchemy session for a specific database."""
    safe_dbname = re.sub(r"[^a-zA-Z0-9_-]", "", dbname) or _primary_database_name()
    get_engine_for_db(safe_dbname, ensure_schema=ensure_schema)
    with _ENGINE_LOCK:
        maker = _SESSION_MAKERS[safe_dbname]
    return maker()


def get_admin_session() -> Session:
    raw_url = get_settings().database_url
    if raw_url.startswith("sqlite"):
        return PrimarySessionLocal()
    target = _primary_database_name()
    if is_single_database_mode():
        return get_session_for_db(target)
    dbname = os.getenv("ADMIN_DB_NAME", "").strip() or target or "postgres"
    return get_session_for_db(dbname)


def master_database_name_for(business_type: str) -> str:
    """Resolve a business type to an existing shared master catalog database."""
    safe_type = business_type.lower().strip()
    if safe_type == "food":
        safe_type = "restaurant"
    if safe_type not in {"medical", "grocery", "restaurant", "stationery", "dairy"}:
        safe_type = "grocery"
    return f"master_{safe_type}"


def _normalize_master_key(business_type_or_dbname: str) -> str:
    raw = (business_type_or_dbname or "").strip().lower()
    if raw.startswith("master_"):
        return raw
    return master_database_name_for(raw)


def is_master_db_unavailable(business_type_or_dbname: str) -> bool:
    """Return True while the circuit breaker is open for a master catalog database."""
    key = _normalize_master_key(business_type_or_dbname)
    now = time.monotonic()
    with _MASTER_CB_LOCK:
        failed_at = _MASTER_DB_FAILURES.get(key)
        if failed_at is None:
            return False
        if now - failed_at >= _MASTER_DB_UNAVAILABLE_TTL_SECONDS:
            _MASTER_DB_FAILURES.pop(key, None)
            return False
        return True


def record_master_db_failure(business_type_or_dbname: str) -> None:
    """Open the circuit breaker for a master catalog database for 120 seconds."""
    key = _normalize_master_key(business_type_or_dbname)
    with _MASTER_CB_LOCK:
        _MASTER_DB_FAILURES[key] = time.monotonic()


def clear_master_db_failure(business_type_or_dbname: str) -> None:
    """Clear the circuit breaker state for a master catalog database."""
    key = _normalize_master_key(business_type_or_dbname)
    with _MASTER_CB_LOCK:
        _MASTER_DB_FAILURES.pop(key, None)


def get_master_session(business_type: str) -> Session:
    # Master catalogs are immutable, shared databases. They remain separate
    # PostgreSQL databases even when each business's operational data is stored
    # in the shared application database.
    dbname = master_database_name_for(business_type)
    if is_master_db_unavailable(dbname):
        raise RuntimeError(
            f"Master catalog database {dbname} is temporarily unavailable (circuit breaker open)"
        )
    return get_session_for_db(dbname)


def get_local_session(local_database_name: str, *, ensure_schema: bool = True) -> Session:
    if is_single_database_mode():
        return get_session_for_db(_primary_database_name(), ensure_schema=ensure_schema)
    return get_session_for_db(local_database_name, ensure_schema=ensure_schema)


def _run_alembic_upgrade(target_url: str) -> None:
    """Run Alembic `upgrade head` programmatically against `target_url`."""
    from alembic.config import Config
    from alembic.runtime.environment import EnvironmentContext
    from alembic.script import ScriptDirectory

    alembic_cfg = Config(str(_BACKEND_DIR / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(_BACKEND_DIR / "migrations"))
    script = ScriptDirectory.from_config(alembic_cfg)

    def _upgrade_to_head(rev, _context):
        return script._upgrade_revs("head", rev)

    tenant_engine = create_engine(target_url, poolclass=pool.NullPool)
    try:
        with tenant_engine.connect() as connection:
            with EnvironmentContext(
                alembic_cfg,
                script,
                fn=_upgrade_to_head,
                as_sql=False,
                starting_rev=None,
                destination_rev="head",
            ) as env_ctx:
                env_ctx.configure(connection=connection, target_metadata=None)
                with env_ctx.begin_transaction():
                    env_ctx.run_migrations()
    finally:
        tenant_engine.dispose()


def provision_new_business_database(
    business_id: int | str,
    business_type: str,
    business_name: str,
    owner_email: str,
) -> str:
    """Create an isolated PostgreSQL database for one business and migrate via Alembic.

    Shared-database fallback is disabled here because callers that invoke this
    function expect dedicated physical isolation.
    """
    if is_single_database_mode():
        raise RuntimeError(
            "Dedicated per-business databases are required; shared-database mode "
            "is not supported for local operational data"
        )
    if get_settings().database_url.startswith("sqlite"):
        raise RuntimeError("Dedicated per-business databases require PostgreSQL")
    local_dbname = f"local_business_{str(business_id).strip().lower()}"
    if not re.fullmatch(r"local_business_[a-f0-9-]+", local_dbname):
        raise ValueError(f"Invalid business database identifier: {local_dbname!r}")

    try:
        import psycopg

        with psycopg.connect(_migration_url_for("postgres", sqlalchemy_driver=False), autocommit=True) as conn:
            if not conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (local_dbname,)).fetchone():
                conn.execute(f'CREATE DATABASE "{local_dbname}"')

        _run_alembic_upgrade(_migration_url_for(local_dbname, sqlalchemy_driver=True))

        master_dbname = master_database_name_for(business_type)
        with psycopg.connect(_migration_url_for(local_dbname, sqlalchemy_driver=False), autocommit=False) as local_conn:
            with local_conn.transaction():
                local_conn.execute("SELECT set_config('app.super_admin', 'true', true)")
                local_conn.execute(
                    """INSERT INTO businesses (id, name, business_type, master_database_name, local_database_name, owner_email)
                       VALUES (%s, %s, %s, %s, %s, %s)
                       ON CONFLICT (owner_email) DO NOTHING""",
                    (str(business_id), business_name, business_type, master_dbname, local_dbname, owner_email),
                )
                local_conn.execute(
                    """INSERT INTO suppliers (id, business_id, name, email, phone)
                       VALUES (gen_random_uuid(), %s, 'Primary Supplier', %s, '+91 9000000000')
                       ON CONFLICT (business_id, name) DO NOTHING""",
                    (str(business_id), owner_email),
                )
    except Exception as exc:
        raise RuntimeError(f"Could not provision isolated database {local_dbname}") from exc

    return local_dbname
