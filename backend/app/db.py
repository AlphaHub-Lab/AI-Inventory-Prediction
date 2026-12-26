import contextvars
import logging
import os
import time
from typing import Any
from sqlalchemy import create_engine, event, func, inspect as sqlalchemy_inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker
from fastapi import Request
from .config import get_settings, normalize_database_url
from .security import InvalidTokenError, decode_token

logger = logging.getLogger("db")
settings = get_settings()

# Backward-compatible alias used by older scripts/migrations.
_sqlalchemy_database_url = normalize_database_url

# Per-request SQL telemetry populated by cursor listeners when middleware initializes it.
db_query_stats_var: contextvars.ContextVar[dict[str, float | int] | None] = contextvars.ContextVar(
    "db_query_stats", default=None
)


def reset_db_stats() -> dict[str, float | int]:
    """Initialize per-request SQL query count and duration tracking."""
    stats: dict[str, float | int] = {"count": 0, "duration_ms": 0.0}
    db_query_stats_var.set(stats)
    return stats


def get_db_stats() -> dict[str, float | int]:
    """Return accumulated SQL query count and duration (ms) for the active context."""
    stats = db_query_stats_var.get()
    if stats is None:
        return {"count": 0, "duration_ms": 0.0}
    return {
        "count": int(stats["count"]),
        "duration_ms": round(float(stats["duration_ms"]), 2),
    }


def _redact_email(email: str) -> str:
    if not email or "@" not in email:
        return "***"
    local, _, domain = email.partition("@")
    return f"{local[:1]}***@{domain}"


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        logger.warning("Invalid integer for %s=%r; using default %s", name, raw, default)
        return default


def _bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw in ("0", "false", "no", "off"):
        return False
    logger.warning("Invalid boolean for %s=%r; using default %s", name, raw, default)
    return default


def is_transaction_pooler_url(url: str) -> bool:
    """True when URL targets a transaction-mode pooler (e.g., Supavisor on :6543)."""
    return ":6543" in url or os.getenv("PG_TRANSACTION_POOLER", "").strip().lower() in ("1", "true", "yes")


def build_postgres_connect_args(url: str, *, connect_timeout: int) -> dict[str, Any]:
    """Build psycopg 3 connect args with TCP keepalives and pooler safety."""
    connect_args: dict[str, Any] = {
        "connect_timeout": connect_timeout,
        "keepalives": 1,
        "keepalives_idle": 30,
        "keepalives_interval": 10,
        "keepalives_count": 5,
    }
    if is_transaction_pooler_url(url):
        connect_args["prepare_threshold"] = None
    return connect_args


def attach_query_stats_listeners(target_engine) -> None:
    """Attach lightweight cursor timing listeners to track SQL count/duration."""

    @event.listens_for(target_engine, "before_cursor_execute")
    def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        if db_query_stats_var.get() is not None:
            conn.info.setdefault("_query_start_times", []).append(time.perf_counter())

    @event.listens_for(target_engine, "after_cursor_execute")
    def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
        stack = conn.info.get("_query_start_times")
        if stack:
            elapsed_ms = (time.perf_counter() - stack.pop()) * 1000.0
            stats = db_query_stats_var.get()
            if stats is not None:
                stats["count"] = int(stats["count"]) + 1
                stats["duration_ms"] = float(stats["duration_ms"]) + elapsed_ms

    @event.listens_for(target_engine, "handle_error")
    def _handle_query_error(exception_context):
        conn = getattr(exception_context, "connection", None)
        if conn is not None:
            stack = conn.info.get("_query_start_times")
            if stack:
                stack.pop()


db_url = normalize_database_url(settings.database_url)
is_serverless = bool(
    os.getenv("VERCEL")
    or os.getenv("VERCEL_ENV")
    or os.getenv("AWS_LAMBDA_FUNCTION_NAME")
)
default_pre_ping = False if "pooler.supabase.com" in db_url else True
engine_kwargs: dict[str, Any] = {
    "pool_pre_ping": _bool_env("DB_POOL_PRE_PING", default_pre_ping),
}
if not db_url.startswith("sqlite"):
    pool_size = _int_env("DB_POOL_SIZE", 2 if is_serverless else 5)
    max_overflow = _int_env("DB_MAX_OVERFLOW", 3 if is_serverless else 5)
    pool_timeout = _int_env("DB_POOL_TIMEOUT", 10)
    pool_recycle = _int_env("DB_POOL_RECYCLE", 900)
    connect_timeout = 10 if is_serverless else 30
    engine_kwargs.update({
        "pool_recycle": pool_recycle,
        "pool_size": pool_size,
        "max_overflow": max_overflow,
        "pool_timeout": pool_timeout,
        "connect_args": build_postgres_connect_args(db_url, connect_timeout=connect_timeout),
    })
else:
    engine_kwargs["connect_args"] = {"check_same_thread": False}

engine = create_engine(db_url, **engine_kwargs)
attach_query_stats_listeners(engine)


class TenantAwareSession(Session):
    """Avoid returning a cross-tenant object from SQLAlchemy's identity map."""

    def get(self, entity, ident, **kwargs):
        cached = None
        mapper = sqlalchemy_inspect(entity, raiseerr=False)
        if mapper is not None:
            identity_key = self.identity_key(
                mapper.class_,
                ident=ident,
                identity_token=kwargs.get("identity_token"),
            )
            cached = self.identity_map.get(identity_key)

        business_id = self.info.get("business_id")
        if (
            cached is not None
            and mapper is not None
            and "business_id" in mapper.attrs
            and business_id is not None
            and not self.info.get("super_admin")
            and getattr(cached, "business_id", None) != business_id
        ):
            return None

        needs_query = (
            cached is None
            or sqlalchemy_inspect(cached).expired
            or bool(kwargs.get("populate_existing"))
            or bool(kwargs.get("with_for_update"))
        )
        if needs_query:
            apply_database_tenant_context(self)
        return super().get(entity, ident, **kwargs)


def apply_database_tenant_context(session: Session) -> None:
    """Set transaction-local PostgreSQL context used by row-level security policies."""
    if session.get_bind().dialect.name != "postgresql":
        return

    context = (
        str(session.info.get("business_id") or ""),
        "true" if session.info.get("super_admin") else "false",
        str(session.info.get("auth_email") or ""),
    )
    connection = session.connection()
    transaction = session.get_transaction()
    applied = session.info.get("_rls_context_applied")
    if applied is not None and applied[0] is transaction and applied[1] == context:
        return

    connection.execute(
        text("""
            SELECT set_config('app.business_id', :business_id, true),
                   set_config('app.super_admin', :super_admin, true),
                   set_config('app.auth_email', :auth_email, true)
        """),
        {
            "business_id": context[0],
            "super_admin": context[1],
            "auth_email": context[2],
        },
    )
    session.info["_rls_context_applied"] = (transaction, context)


@event.listens_for(Session, "after_transaction_end")
def clear_transaction_tenant_context(session: Session, transaction) -> None:
    """Forget the cached context when its transaction or a savepoint ends."""
    if transaction.parent is None or transaction.nested:
        session.info.pop("_rls_context_applied", None)


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine, class_=TenantAwareSession)


class Base(DeclarativeBase):
    pass


def extract_request_token(request: Request, bearer_token: str | None = None) -> str | None:
    """Extract access token from explicit bearer value, Authorization header, or cookies."""
    if bearer_token and bearer_token.strip():
        return bearer_token.strip()
    authorization = request.headers.get("authorization", "")
    token = authorization[7:].strip() if authorization.lower().startswith("bearer ") else None
    return token or request.cookies.get("session_token") or request.cookies.get("access_token")


def apply_user_context_to_session(session: Session, user) -> None:
    """Apply validated user tenant context onto a SQLAlchemy session."""
    session.info["auth_email"] = user.email
    if user.role == "admin":
        session.info["super_admin"] = True
        session.info.pop("business_id", None)
    elif user.business_id is not None:
        session.info["business_id"] = user.business_id
        session.info.pop("super_admin", None)


def clear_auth_context_from_session(session: Session) -> None:
    """Remove authentication and tenant scoping attributes from a session."""
    session.info.pop("auth_email", None)
    session.info.pop("super_admin", None)
    session.info.pop("business_id", None)


def resolve_authenticated_user(session: Session, token: str, request: Request):
    """Validate an access token with a single joined User/Business/AuthSession query.

    Returns ``(user, error_code)`` where ``error_code`` is ``None`` on success or
    one of ``"invalid_token"``, ``"inactive_session"``, or ``"inactive_business"``.
    Caches validated state on ``request.state`` so downstream dependencies avoid
    duplicate lookups.
    """
    cached_user = getattr(request.state, "_cached_auth_user", None)
    cached_token = getattr(request.state, "_cached_auth_token", None)
    if cached_user is not None and cached_token == token:
        apply_user_context_to_session(session, cached_user)
        return cached_user, None

    try:
        payload = decode_token(token, get_settings().secret_key)
    except InvalidTokenError:
        logger.debug("JWT decode failed for path %s", request.url.path)
        return None, "invalid_token"
    except Exception:
        logger.debug("Unexpected error decoding token for path %s", request.url.path)
        return None, "invalid_token"

    sub = payload.get("sub")
    sid = payload.get("sid")
    if payload.get("type") != "access" or not sub or not sid:
        return None, "invalid_token"

    # Import at request time to avoid a cycle (models imports Base from this module).
    from .models import AuthSession, Business, User, utc_now

    normalized_email = str(sub).strip().lower()
    session.info["auth_email"] = normalized_email
    row = (
        session.query(User, Business, AuthSession.id)
        .outerjoin(Business, User.business_id == Business.id)
        .join(AuthSession, AuthSession.user_id == User.id)
        .filter(
            func.lower(User.email) == normalized_email,
            User.is_active.is_(True),
            AuthSession.id == str(sid),
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > utc_now(),
        )
        .first()
    )
    if not row:
        clear_auth_context_from_session(session)
        logger.debug(
            "Token user/session inactive or missing for %s (%s)",
            request.url.path,
            _redact_email(normalized_email),
        )
        return None, "inactive_session"

    user, business, _session_id = row
    if user.role != "admin":
        if not business or not business.is_active:
            clear_auth_context_from_session(session)
            return None, "inactive_business"
        user.business_name_val = business.name
        user.business_type_val = business.business_type
        user.local_database_name_val = business.local_database_name or f"local_business_{business.id}"
        user.master_database_name_val = business.master_database_name or f"master_{business.business_type}"
    else:
        user.business_name_val = "System Administration"
        user.business_type_val = "all"
        user.local_database_name_val = None
        user.master_database_name_val = None

    apply_user_context_to_session(session, user)
    request.state._cached_auth_user = user
    request.state._cached_auth_token = token
    request.state._request_auth_tuple = (user.id, user.email, user.role, user.business_id)
    return user, None


def get_db(request: Request):
    from .database_manager import is_single_database_mode

    shared_mode = is_single_database_mode()
    existing_primary = getattr(request.state, "_primary_db", None) if shared_mode else None
    if existing_primary is not None:
        yield existing_primary
        return

    db = SessionLocal()
    request.state._primary_db = db
    try:
        # Shared-schema business tables must be filtered for the authenticated
        # tenant. The auth endpoints are excluded so a stale browser session
        # cannot prevent a user from signing into a different account.
        if not request.url.path.startswith("/api/auth/"):
            token = extract_request_token(request)
            if token:
                resolve_authenticated_user(db, token, request)
        yield db
    finally:
        if getattr(request.state, "_primary_db", None) is db:
            request.state._primary_db = None
        db.close()
